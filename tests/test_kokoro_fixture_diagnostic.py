"""Kokoro audition regressions with no neural model initialization."""

import base64
import struct
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from benchmarks.stt_characterization import run_kokoro_fixture as audition
from core import resource_manager as resources


GIB = 1 << 30
FINGERPRINT = "a" * 64
ID = resources.KOKORO_CHARACTERIZATION_MODEL


def samples(physical_mib=6 * 1024):
    snapshot = resources.ResourceSnapshot(
        physical_mib, 0.5, 0.0, resources.MemoryPressure.NORMAL, None, None, 8 * GIB,
    )
    return tuple(resources.CharacterizationSample(90 + i / 4, snapshot) for i in range(41))


def submit(manager, **kwargs):
    with patch.object(resources.time, "monotonic", return_value=100):
        return manager.request_characterization(
            run_id="test-isabella", fingerprint=FINGERPRINT, max_commit_bytes=2 * GIB,
            page_size=4096, baseline=samples(), **kwargs,
        )


def effective():
    return {"providers": [audition.PROVIDER], "intra_threads": 1, "inter_threads": 1,
            "execution_mode": "sequential", "source_rate_hz": 24000}


class KokoroDiagnosticTests(unittest.TestCase):
    def test_allowlist_shared_slot_limits_and_whisper_default(self):
        manager = resources.ResourceManager()
        for invalid in ("kokoro:other", "arbitrary-model", None, []):
            self.assertEqual(submit(manager, model_id=invalid).reason, "INVALID_CHARACTERIZATION_REQUEST")
        lease = submit(manager, model_id=ID).lease
        self.assertEqual((lease.model_id, lease.physical_floor, lease.commit_floor, lease.budget),
                         (ID, 3 * GIB, 3 * GIB, 2 * GIB))
        self.assertEqual((lease.deadline, lease.work_deadline), (280, 272))
        self.assertEqual(submit(manager).reason, "HEAVY_WORK_BUSY")
        self.assertTrue(lease.finish(cleanup_verified=True))
        self.assertEqual(manager.telemetry_snapshot()["profiles"], [])
        whisper = submit(manager).lease
        self.assertEqual(whisper.model_id, "faster-whisper:base")
        self.assertEqual(submit(manager, model_id=ID).reason, "HEAVY_WORK_BUSY")
        with self.assertRaisesRegex(ValueError, "Kokoro characterization lease required"):
            audition.AuditionWorker(whisper)
        self.assertTrue(whisper.finish(cleanup_verified=True))

    def test_worker_does_not_start_when_admission_is_denied(self):
        manager = resources.ResourceManager()
        sampler = SimpleNamespace(baseline=lambda: samples(3 * 1024), thread=Mock(), stop=threading.Event())
        sampler.thread.is_alive.return_value = False
        result = {"run_id": "denied"}
        with (patch.object(audition, "get_resource_manager", return_value=manager),
              patch.object(audition, "SafetySampler", return_value=sampler),
              patch.object(audition, "AuditionWorker") as worker,
              patch.object(resources.time, "monotonic", return_value=100)):
            with self.assertRaisesRegex(audition.Blocked, "BLOCKED_INSUFFICIENT_HEADROOM"):
                audition.characterize(result, {"test": "no launch"})
        worker.assert_not_called()
        self.assertTrue(sampler.stop.is_set())
        self.assertEqual(manager.active_lease_count, 0)

    def test_watchdog_abort_and_cleanup_requirement(self):
        manager = resources.ResourceManager()
        lease = submit(manager, model_id=ID).lease
        worker = Mock()
        worker.abort.side_effect = lease.revoke
        sampler = SimpleNamespace(error=None, latest=samples()[-1])
        with patch.object(resources.time, "monotonic", return_value=100):
            lease.attach(b"worker")
        with patch.object(resources.time, "monotonic", return_value=101):
            self.assertEqual(audition.Watchdog(sampler, lease, worker).check(), "STALE_SAFETY_SAMPLE")
        worker.abort.assert_called_once_with("STALE_SAFETY_SAMPLE")
        self.assertFalse(lease.finish(cleanup_verified=True))
        self.assertEqual(manager.active_lease_count, 1)
        lease.attest_cleanup(b"worker")
        self.assertTrue(lease.finish(cleanup_verified=True))

    @unittest.skipUnless(sys.platform == "win32", "Windows Job Object required")
    def test_native_worker_handshake_and_cleanup_without_synthesis(self):
        manager = resources.ResourceManager()
        shift = time.monotonic() - 100
        baseline = tuple(resources.CharacterizationSample(row.started + shift, row.snapshot) for row in samples())
        decision = manager.request_characterization(
            run_id="native-handshake", model_id=ID, fingerprint=FINGERPRINT, max_commit_bytes=2 * GIB,
            page_size=4096, baseline=baseline,
        )
        self.assertIsNotNone(decision.lease, decision.reason)
        worker = audition.AuditionWorker(decision.lease)
        try:
            worker.start()
            worker.ping()
            snapshot = worker.snapshot()
            identity = snapshot["characterization_identity"]
            self.assertEqual(identity["verified_commit_limit_bytes"], 2 * GIB)
            self.assertIn(identity["interpreter"]["pid"], identity["job_pids_at_ready"])
        finally:
            stopped = worker.stop()
            released = decision.lease.finish(cleanup_verified=stopped)
        self.assertTrue(stopped)
        self.assertTrue(released)
        snapshot = worker.snapshot()
        self.assertTrue(snapshot["job_empty_verified"])
        self.assertEqual(snapshot["io_threads_alive"], 0)

    def test_resamples_then_verifies_duration_and_samples(self):
        source = (np.sin(np.arange(2400) * 0.2) * 0.5).astype(np.float32)
        pcm, evidence = audition.convert_pcm(source, 24000)
        self.assertEqual((len(pcm), evidence["samples"], evidence["duration_seconds"]), (3200, 1600, 0.1))
        self.assertEqual((evidence["encoding"], evidence["rate_hz"], evidence["channels"]), ("pcm_s16le", 16000, 1))
        for invalid, regex in ((np.zeros(72001), "FIXTURE_TOO_LONG"), (np.ones(2400), "PCM_CLIPPING"),
                               (np.full(2400, np.nan), "INVALID_KOKORO_AUDIO"),
                               (np.zeros((2, 2400)), "INVALID_KOKORO_AUDIO")):
            with self.subTest(regex=regex), self.assertRaisesRegex(audition.DiagnosticError, regex):
                audition.convert_pcm(invalid, 24000)
        for invalid, regex in ((b"\x01", "INVALID_PCM_LENGTH"), (b"\x00\x80", "PCM_CLIPPING"),
                               (b"\xff\x7f", "PCM_CLIPPING"), (b"\x00\x00", "PCM_SILENT")):
            with self.subTest(regex=regex), self.assertRaisesRegex(audition.DiagnosticError, regex):
                audition.pcm_metadata(invalid)

    def test_validates_cpu_fingerprint_and_pcm_before_publication(self):
        raw = struct.pack("<hh", 110, -400)
        reply = {"elapsed_ns": 10, "observed": audition.digest({"requested": FINGERPRINT, "effective": effective()}),
                 "effective": {"runtime": effective(), "synthesis_elapsed_ns": 5,
                               "fixture": audition.pcm_metadata(raw), "pcm_base64": base64.b64encode(raw).decode()}}
        result = {}
        self.assertEqual(audition.verify_reply(reply, FINGERPRINT, result), raw)
        self.assertNotIn("pcm_base64", result["synthesis"])
        reply["effective"]["pcm_base64"] = base64.b64encode(struct.pack("<hh", 10, -400)).decode()
        with self.assertRaisesRegex(audition.DiagnosticError, "PCM_INTEGRITY_MISMATCH"):
            audition.verify_reply(reply, FINGERPRINT, {})
        reply["effective"]["runtime"]["providers"] = ["OtherExecutionProvider"]
        with self.assertRaisesRegex(audition.DiagnosticError, "RUNTIME_UNSUPPORTED"):
            audition.verify_reply(reply, FINGERPRINT, {})

    def test_exact_synthesis_configuration_one_call(self):
        contract = {"fixed": "contract"}
        source = (np.sin(np.arange(2400) * 0.2) * 0.5).astype(np.float32)
        converted = audition.convert_pcm(source, 24000)
        kokoro = Mock()
        kokoro.get_voices.return_value = ["bf_isabella"]
        kokoro.create.return_value = source, 24000
        session = Mock()
        session.get_providers.return_value = [audition.PROVIDER]
        session.get_session_options.return_value = SimpleNamespace(intra_op_num_threads=1,
            inter_op_num_threads=1, execution_mode="sequential")
        runtime = SimpleNamespace(disable_telemetry_events=Mock(), SessionOptions=SimpleNamespace,
            ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"), InferenceSession=Mock(return_value=session))
        factory = Mock(return_value=kokoro)
        with (patch.object(audition, "request_contract", return_value=contract), patch.dict(audition.os.environ),
              patch.object(audition, "convert_pcm", return_value=converted) as converter,
              patch.dict(sys.modules, {"onnxruntime": runtime, "kokoro_onnx": SimpleNamespace(
                  Kokoro=SimpleNamespace(from_session=factory))})):
            reply = audition.audition(str(audition.RESOURCES), audition.digest(contract))
            self.assertEqual(audition.os.environ["HF_HUB_OFFLINE"], "1")
        runtime.disable_telemetry_events.assert_called_once()
        runtime.InferenceSession.assert_called_once()
        self.assertEqual(runtime.InferenceSession.call_args.kwargs["providers"], [audition.PROVIDER])
        factory.assert_called_once()
        kokoro.create.assert_called_once_with("The blue lantern is on the table.", voice="bf_isabella",
                                             lang="en-gb", speed=1.0)
        converter.assert_called_once_with(source, 24000)
        self.assertEqual(reply["effective"]["runtime"], effective())
        self.assertEqual(reply["effective"]["fixture"]["samples"], 1600)


if __name__ == "__main__":
    unittest.main()
