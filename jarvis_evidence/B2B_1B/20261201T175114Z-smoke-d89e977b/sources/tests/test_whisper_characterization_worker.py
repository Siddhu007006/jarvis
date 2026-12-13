"""Model protocol checks with fakes plus bounded Windows containment probes."""

import ctypes as C
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmarks.stt_characterization import run_smoke as runner
from core.isolated_worker import containment as native, lifecycle as life, protocol as wire
from core.isolated_worker import whisper_characterization as whisper
from core.resource_manager import CharacterizationLease, ResourceManager


class WhisperExperimentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.snapshot = Path(directory.name) / whisper.CACHE_REPOSITORY / "snapshots" / whisper.REVISION
        self.snapshot.mkdir(parents=True)
        for name in whisper.ASSETS:
            (self.snapshot / name).write_bytes(("fake " + name).encode())

    def test_missing_tokenizer_cannot_import_model_or_start_download(self):
        (self.snapshot / "tokenizer.json").unlink()
        imports = []
        original = __import__

        def trace(name, *a, **kw):
            if name in ("ctranslate2", "faster_whisper", "huggingface_hub"):
                imports.append(name)
            return original(name, *a, **kw)

        with patch.dict(os.environ), patch("builtins.__import__", side_effect=trace):
            with self.assertRaisesRegex(whisper.CharacterizationError, "ASSET_MISMATCH"):
                whisper.WhisperExperiment().load(str(self.snapshot), "0" * 64)
        self.assertEqual(imports, [])

    def test_requested_and_effective_fingerprints_and_decode_are_separate(self):
        requested, _ = whisper.requested(self.snapshot)
        key = whisper.digest(requested)
        observed = {}
        def loader(path, **options):
            self.assertEqual(options, whisper.MODEL_ARGS)
            self.assertEqual(path, str(self.snapshot))
            for setting in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
                self.assertEqual(os.environ[setting], "1")
            backend = SimpleNamespace(device="cpu", compute_type="int8_float32", device_index=[0],
                                      num_workers=1, model_is_loaded=True)
            def decode(pcm, **decode_options):
                observed["samples"] = len(pcm)
                self.assertEqual(decode_options, whisper.DECODE_ARGS)
                return iter([SimpleNamespace(text="The blue lantern is on the table.")]), None
            return SimpleNamespace(model=backend, feature_extractor=SimpleNamespace(sampling_rate=16000),
                                   transcribe=decode)
        with patch.dict(os.environ), patch.dict(sys.modules, {
            "ctranslate2": SimpleNamespace(get_supported_compute_types=lambda _: {"int8"}),
            "faster_whisper": SimpleNamespace(WhisperModel=loader),
        }):
            e = whisper.WhisperExperiment()
            with self.assertRaisesRegex(whisper.CharacterizationError, "PROTOCOL_ERROR"):
                e.transcribe(whisper.FIXTURE_SHA256)
            loaded = e.load(str(self.snapshot), key)
            self.assertNotEqual(key, loaded["observed"])
            self.assertEqual(loaded["effective"]["compute_type"], "int8_float32")
            self.assertEqual(e.transcribe(whisper.FIXTURE_SHA256)["segments"], 1)
            self.assertEqual(observed["samples"], whisper.FIXTURE_BYTES // 2)

    def test_changed_bytes_and_unrecognized_effective_compute_type_are_rejected(self):
        requested, _ = whisper.requested(self.snapshot)
        key = whisper.digest(requested)
        (self.snapshot / "model.bin").write_bytes(b"changed")
        with patch.dict(os.environ):
            with self.assertRaisesRegex(whisper.CharacterizationError, "ASSET_MISMATCH"):
                whisper.WhisperExperiment().load(str(self.snapshot), key)
        requested, _ = whisper.requested(self.snapshot)
        backend = SimpleNamespace(device="cpu", compute_type="float32", device_index=[0],
                                  num_workers=1, model_is_loaded=True)
        model = SimpleNamespace(model=backend, feature_extractor=SimpleNamespace(sampling_rate=16000))
        with patch.dict(os.environ), patch.dict(sys.modules, {
            "ctranslate2": SimpleNamespace(get_supported_compute_types=lambda _: {"int8"}),
            "faster_whisper": SimpleNamespace(WhisperModel=lambda *_a, **_kw: model),
        }):
            with self.assertRaisesRegex(whisper.CharacterizationError, "RUNTIME_UNSUPPORTED"):
                whisper.WhisperExperiment().load(str(self.snapshot), whisper.digest(requested))

    def test_native_and_generic_errors_do_not_imply_job_quota(self):
        self.assertEqual(whisper.exception_code(MemoryError(), "DECODE_FAILED"), "NATIVE_ALLOCATION_FAILED")
        self.assertEqual(whisper.exception_code(RuntimeError("allocation failed"), "MODEL_LOAD_FAILED"),
                         "MODEL_LOAD_FAILED")

    def test_protocol_v2_is_explicit_and_frame_bound_is_unchanged(self):
        frame = wire.Frame(wire.Kind.REQUEST, 1, b"z" * 16,
                           {"op": "LOAD_MODEL", "snapshot": "X:/synthetic", "requested": "a" * 64},
                           wire.CHARACTERIZATION_VERSION)
        encoded = wire.encode(frame)
        (decoded,) = wire.Decoder(wire.CHARACTERIZATION_VERSION).feed(encoded)
        self.assertEqual(decoded, frame)
        (incompatible,) = wire.Decoder().feed(encoded)
        self.assertEqual(incompatible.payload, {})
        with self.assertRaises(wire.ProtocolError):
            wire.validate(wire.Frame(wire.Kind.REQUEST, 1, b"z" * 16,
                                     {"op": "TRANSCRIBE_FIXTURE", "fixture": "mk37_phrase_v1",
                                      "digest": "a" * 64, "audio": "data"}, 2))


@unittest.skipUnless(os.name == "nt", "requires Windows")
class NativeCharacterizationTests(unittest.TestCase):
    def _allocation(self, cap):
        job = native.launch(sys.executable, ("-I", "-B", "-u", str(runner.SCRIPT), "--alloc-probe"),
                            runner.ROOT, native.LaunchGuard(time.monotonic() + 5), commit_cap=cap)
        received = []
        thread = threading.Thread(target=lambda: received.append(job.api.read(job.stdout.value, 4096)), daemon=True)
        thread.start()
        try:
            exit_seen = job.root.ended(time.monotonic() + 5)
            self.assertTrue(exit_seen)
            self.assertEqual(job.root.exit_code(), 0)
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertTrue(job.flags & native.JOB_MEMORY_LIMIT)
            self.assertEqual(job.commit_cap, cap)
            data = json.loads(received[0])
        finally:
            job.job.close()
            self.assertTrue(job.root.ended(time.monotonic() + 3))
            thread.join(3)
            for channel in (job.root.handle, job.stdin, job.stdout, job.stderr):
                channel.close()
        return data

    def test_native_job_cap_denies_one_disposable_allocation_with_control(self):
        below, control = self._allocation(64 << 20), self._allocation(128 << 20)
        self.assertTrue(below[0]["allocated"] and below[0]["freed"])
        self.assertFalse(below[1]["allocated"])
        self.assertTrue(below[1]["win32"])
        self.assertTrue(control[1]["allocated"] and control[1]["freed"])
        print("64/128 MiB controlled native probes:", json.dumps([below, control]))

    def test_native_cap_readback_mismatch_prevents_resume(self):
        class Mismatch(native.Native):
            resumed = False
            def raw(self, name, *args):
                result = super().raw(name, *args)
                if name == "QueryInformationJobObject" and args[1] == 9 and result[0]:
                    C.cast(args[2], C.POINTER(native.ExtendedLimits)).contents.job_mem = 0
                if name == "ResumeThread":
                    self.resumed = True
                return result
        api = Mismatch()
        with self.assertRaisesRegex(native.ContainmentError, "commit limit readback"):
            native.launch(sys.executable, ("-I", "-B", str(runner.SCRIPT), "--alloc-probe"),
                          runner.ROOT, native.LaunchGuard(time.monotonic() + 5),
                          api=api, commit_cap=64 << 20)
        self.assertFalse(api.resumed)

    def test_real_v2_bootstrap_revocation_and_job_cleanup_without_model(self):
        manager = ResourceManager()
        lease = CharacterizationLease(manager, "test", "a" * 64, 64 << 20, 0, 0, time.monotonic())
        worker = life.IsolatedWorker(characterization=lease)
        try:
            worker.start()
            worker.ping()
            with self.assertRaises(life.Unavailable):
                worker.transcribe_fixture(whisper.FIXTURE_SHA256)
            worker.abort("PRESSURE_REVOKED")
            self.assertTrue(worker.join(5), worker.snapshot())
            self.assertIs(worker.state, life.State.FAILED)
            self.assertTrue(worker.snapshot()["job_empty_verified"])
            self.assertTrue(lease.finish(cleanup_verified=True))
        finally:
            worker.stop()

    def test_revocation_reaps_job_while_load_or_decode_write_is_stalled(self):
        class GatedWrite(native.Native):
            def __init__(self):
                super().__init__()
                self.block = False
                self.entered, self.release = threading.Event(), threading.Event()

            def raw(self, name, *args):
                if name == "WriteFile" and self.block:
                    self.entered.set()
                    if not self.release.wait(4):
                        return 0, 995
                    # The job has been terminated and the data must never be sent.
                    return 0, 995
                return super().raw(name, *args)

        for operation in ("load", "decode"):
            with self.subTest(operation=operation):
                manager, api = ResourceManager(), GatedWrite()
                lease = CharacterizationLease(manager, "test", "a" * 64, 64 << 20,
                                               0, 0, time.monotonic())
                worker = life.IsolatedWorker(characterization=lease, _api=api)
                errors = []
                def call():
                    try:
                        if operation == "load":
                            worker.load_model(r"C:\unsubmitted-synthetic", "a" * 64)
                        else:
                            worker.transcribe_fixture(whisper.FIXTURE_SHA256)
                    except Exception as exc:
                        errors.append(exc)
                thread = threading.Thread(target=call)
                try:
                    worker.start()
                    api.block = True
                    if operation == "decode":
                        # Inject the verified-load state. No actual decode or load
                        # request reaches the child in this fault scenario.
                        worker._model_loaded = True
                    thread.start()
                    self.assertTrue(api.entered.wait(2))
                    worker.abort("PRESSURE_REVOKED")
                    thread.join(2)
                    self.assertEqual(len(errors), 1)
                    self.assertEqual(str(errors[0]), "PRESSURE_REVOKED")
                    self.assertTrue(worker._job.root.ended(time.monotonic() + 2))
                    self.assertFalse(lease.finish(cleanup_verified=True))
                    api.release.set()
                    self.assertTrue(worker.join(5), worker.snapshot())
                    self.assertTrue(lease.finish(cleanup_verified=True))
                finally:
                    api.release.set()
                    worker.stop()
                    if thread.ident is not None:
                        thread.join(2)
