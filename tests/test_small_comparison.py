"""Small candidate preparation checks with no network, model imports, or decoding."""

from contextlib import redirect_stderr
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from benchmarks.stt_characterization import run_small_comparison as candidate, small_profile as small
from core import resource_manager as resources
from core.isolated_worker import lifecycle, whisper_characterization as whisper


class SmallComparisonTests(unittest.TestCase):
    def test_candidate_manifest_uses_same_model_and_decode_arguments(self):
        planned, identities = candidate.candidate_requested(Path("unused"), benchmark=True, verify=False)
        self.assertIsNone(identities)
        self.assertEqual(planned["repository"], small.REPOSITORY)
        self.assertEqual(planned["revision"], small.REVISION)
        self.assertEqual(planned["assets"], small.PINS)
        self.assertEqual(planned["model"], whisper.MODEL_ARGS)
        self.assertEqual(planned["decode"], whisper.DECODE_ARGS)
        self.assertEqual(planned["decode"]["beam_size"], 1)
        self.assertNotEqual(whisper.digest(planned), candidate.stt.APPROVED_MODEL)

    def test_assets_match_exact_pin_types_and_reject_tampering(self):
        config = b"{\"example\":1}"
        model = b"fixture weights"
        pins = {"config.json": {"bytes": len(config),
                               "git_blob_sha1": hashlib.sha1(f"blob {len(config)}\0".encode() + config).hexdigest()},
                "model.bin": {"bytes": len(model), "sha256": hashlib.sha256(model).hexdigest()}}
        with tempfile.TemporaryDirectory() as directory, patch.object(small, "PINS", pins):
            path = Path(directory) / small.CACHE_REPOSITORY / "snapshots" / small.REVISION
            path.mkdir(parents=True)
            (path / "config.json").write_bytes(config)
            (path / "model.bin").write_bytes(model)
            self.assertEqual(small.assets(path, whisper=whisper)[0], pins)
            (path / "model.bin").write_bytes(b"different bytes")
            with self.assertRaisesRegex(whisper.CharacterizationError, "ASSET_MISMATCH"):
                small.assets(path, whisper=whisper)

    def test_download_delegates_only_the_four_pinned_files(self):
        path = Path.cwd() / small.CACHE_REPOSITORY / "snapshots" / small.REVISION
        download = Mock(return_value=str(path))
        with patch.dict(sys.modules, huggingface_hub=SimpleNamespace(snapshot_download=download)), \
                patch.object(candidate, "candidate_requested", return_value=({"verified": True}, {})) as verify:
            self.assertTrue(candidate.download(path)[0]["verified"])
        self.assertEqual(download.call_args.kwargs["repo_id"], small.REPOSITORY)
        self.assertEqual(download.call_args.kwargs["revision"], small.REVISION)
        self.assertEqual(download.call_args.kwargs["allow_patterns"], list(small.PINS))
        self.assertFalse(download.call_args.kwargs["token"])
        verify.assert_called_once_with(path, benchmark=True)

    def test_live_command_requires_confirmation_before_cache_or_download(self):
        with patch.object(candidate, "snapshot_path") as path, patch.object(candidate, "download") as download, \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            candidate.main(["--authorize-live"])
        path.assert_not_called()
        download.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "native Windows Job Object")
    def test_small_lease_starts_fixed_worker_and_verifies_native_cleanup_without_model(self):
        manager = resources.ResourceManager()
        admitted = candidate.SmallAdmission(manager)
        gib = 1 << 30
        snapshot = resources.ResourceSnapshot(6 * 1024, .5, 0, resources.MemoryPressure.NORMAL, None, None, 8 * gib)
        start = time.monotonic() - 10.1
        baseline = tuple(resources.CharacterizationSample(start + i / 4, snapshot) for i in range(41))
        lease = admitted.request_characterization(run_id="small-handshake", fingerprint="c" * 64,
                                                  max_commit_bytes=2 * gib, page_size=4096, baseline=baseline).lease
        self.assertIsNotNone(lease)
        self.assertEqual(lease.model_id, resources.WHISPER_SMALL_CHARACTERIZATION_MODEL)
        with self.assertRaisesRegex(ValueError, "benchmark protocol"):
            lifecycle.IsolatedWorker(characterization=lease)
        worker = lifecycle.IsolatedWorker(characterization=lease, benchmark=True)
        self.assertEqual(Path(worker.argv[3]).name, "small_profile.py")
        try:
            worker.start()
            worker.ping()
            self.assertEqual(worker.inspect_job()["job_commit_limit_bytes"], lease.budget)
            self.assertEqual(admitted.active_lease_count, 1)
            with tempfile.TemporaryDirectory() as directory:
                missing = Path(directory) / small.CACHE_REPOSITORY / "snapshots" / small.REVISION
                with self.assertRaisesRegex(lifecycle.OperationError, "ASSET_MISMATCH"):
                    worker.load_model(missing, lease.fingerprint)
        finally:
            stopped = worker.stop()
            released = lease.finish(cleanup_verified=stopped)
        self.assertTrue(stopped and released)
        self.assertTrue(worker.snapshot()["job_empty_verified"])
        self.assertEqual(worker.snapshot()["io_threads_alive"], 0)
        self.assertEqual(admitted.active_lease_count, 0)
