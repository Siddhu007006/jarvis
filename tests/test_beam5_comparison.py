"""Beam-5 profile checks and a native worker handshake without model loading."""

import io
import runpy
import sys
import time
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from benchmarks.stt_characterization import run_beam5_comparison as beam
from core import resource_manager as resources


class Beam5Tests(unittest.TestCase):
    def test_candidate_changes_only_beam_and_has_a_distinct_fingerprint(self):
        baseline = {"decode": beam.whisper.DECODE_ARGS, "assets": {"test": "test"}}
        with patch.object(beam.whisper, "requested", return_value=(baseline, {"file": 1})), \
                patch.object(beam.stt, "APPROVED_MODEL", beam.whisper.digest(baseline)):
            candidate, identities = beam.candidate_requested(Path("model"), benchmark=True)
        self.assertEqual(identities, {"file": 1})
        self.assertEqual(candidate, {**baseline, "decode": {**baseline["decode"], "beam_size": 5}})
        self.assertEqual(baseline["decode"]["beam_size"], 1)
        self.assertNotEqual(beam.whisper.digest(candidate), beam.whisper.digest(baseline))

    def test_worker_entrypoint_sets_fixed_beam_on_the_worker_module(self):
        argv = ["beam5_worker.py", "--benchmark", "--pipe-handles", "1", "2", "3"]
        whisper = SimpleNamespace(DECODE_ARGS=dict(beam.whisper.DECODE_ARGS))
        child = SimpleNamespace(main=Mock(return_value=0))
        path = Path(beam.__file__).with_name("beam5_worker.py")
        with patch.dict(sys.modules, whisper_characterization=whisper, worker=child), \
                patch.object(sys, "argv", argv), patch.object(sys, "path", sys.path.copy()), \
                self.assertRaises(SystemExit) as exit_code:
            runpy.run_path(str(path), run_name="__main__")
        self.assertEqual(exit_code.exception.code, 0)
        self.assertEqual(whisper.DECODE_ARGS, {**beam.whisper.DECODE_ARGS, "beam_size": 5})
        child.main.assert_called_once()

    def test_unconfirmed_live_command_does_not_read_or_launch(self):
        with patch.object(beam, "read_baseline") as read, redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            beam.main(["--authorize-live"])
        read.assert_not_called()

    def test_session_override_restores_runner_references(self):
        original = (beam.stt.runner.lifecycle, beam.stt.runner.whisper)

        def run(*args):
            self.assertIs(beam.stt.runner.lifecycle.IsolatedWorker, beam.Beam5Worker)
            self.assertIs(beam.stt.runner.whisper.requested, beam.candidate_requested)
            return args

        with patch.object(beam.stt.runner, "run_session", side_effect=run):
            self.assertEqual(beam.run_candidate_session("test"), ("test",))
        self.assertEqual((beam.stt.runner.lifecycle, beam.stt.runner.whisper), original)

    @unittest.skipUnless(sys.platform == "win32", "native Windows Job Object")
    def test_native_beam5_entrypoint_handshake_and_cleanup_without_model(self):
        manager = resources.ResourceManager()
        gib = 1 << 30
        snapshot = resources.ResourceSnapshot(6 * 1024, .5, 0, resources.MemoryPressure.NORMAL, None, None, 8 * gib)
        start = time.monotonic() - 10.1
        baseline = tuple(resources.CharacterizationSample(start + i / 4, snapshot) for i in range(41))
        lease = manager.request_characterization(run_id="beam5-handshake", fingerprint="b" * 64,
                                                 max_commit_bytes=2 * gib, page_size=4096, baseline=baseline).lease
        self.assertIsNotNone(lease)
        worker = beam.Beam5Worker(characterization=lease, benchmark=True)
        try:
            worker.start()
            worker.ping()
            self.assertEqual(worker.inspect_job()["job_commit_limit_bytes"], lease.budget)
        finally:
            stopped = worker.stop()
            released = lease.finish(cleanup_verified=stopped)
        self.assertTrue(stopped and released)
        self.assertTrue(worker.snapshot()["job_empty_verified"])
        self.assertEqual(worker.snapshot()["io_threads_alive"], 0)
        self.assertEqual(manager.active_lease_count, 0)
