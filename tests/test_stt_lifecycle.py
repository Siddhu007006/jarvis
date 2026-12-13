from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import wave
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch

from core import stt
from core.resource_manager import (
    MemoryPressure, ModelResourceProfile, ResourceManager, ResourceSnapshot,
)


class _FakeWhisperModel:
    def transcribe(self, *_args, **_kwargs):
        segments = [SimpleNamespace(text="recognized command", avg_logprob=-0.2)]
        info = SimpleNamespace(language="en", language_probability=0.99)
        return iter(segments), info


class _FakeVoskRecognizer:
    def __init__(self, *_args):
        pass

    def SetWords(self, _enabled):
        pass

    def SetGrammar(self, _grammar):
        pass

    def AcceptWaveform(self, _data):
        return False

    def FinalResult(self):
        return json.dumps({"text": "vosk fallback"})


class STTLifecycleTests(unittest.TestCase):
    def setUp(self):
        stt._whisper_model = None
        stt._vosk_model = None
        stt._set_stt_status(stt.STTState.UNINITIALIZED)
        self.manager = ResourceManager()
        self.snapshot = ResourceSnapshot(
            4096, .5, 0, MemoryPressure.NORMAL, 1000, 100_000, 99_000,
        )
        self.manager.sample = lambda: self.snapshot

    def add_whisper_profile(self, peak=1000, reserve=500):
        self.manager.register_model_profile(ModelResourceProfile(
            "stt", "faster-whisper:base", peak, reserve, "test-fixture",
        ))

    def add_vosk_profile(self, peak=500, reserve=100):
        self.manager.register_model_profile(ModelResourceProfile(
            "stt", "vosk:en-us", peak, reserve, "test-fixture",
        ))

    def test_verified_cpu_torch_wheel_does_not_import_torch_for_model_load(self):
        model = _FakeWhisperModel()
        fake_whisper = ModuleType("faster_whisper")
        fake_whisper.WhisperModel = unittest.mock.Mock(return_value=model)
        with patch.object(stt, "_torch_distribution_is_cpu_only", return_value=True), \
             patch.dict(sys.modules, {"faster_whisper": fake_whisper, "torch": None}):
            self.assertIs(stt._get_model(SimpleNamespace(active=True), "base"), model)
        fake_whisper.WhisperModel.assert_called_once_with("base", device="cpu", compute_type="int8")

    def test_unverified_torch_uses_original_cuda_selection(self):
        fake_torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True,
                                                          get_device_name=lambda _index: "test"))
        with patch.object(stt, "_torch_distribution_is_cpu_only", return_value=False), \
             patch.dict(sys.modules, {"torch": fake_torch}):
            self.assertEqual(stt._whisper_device(), ("cuda", "float16"))

    def test_cpu_distribution_shortcut_rejects_shadowed_module(self):
        package = SimpleNamespace(version="2.15.0+cpu", locate_file=lambda _name: Path("/actual/torch/__init__.py"))
        with patch("importlib.metadata.distribution", return_value=package), \
             patch("importlib.util.find_spec", return_value=SimpleNamespace(origin="/other/torch/__init__.py")):
            self.assertFalse(stt._torch_distribution_is_cpu_only())

    def test_cpu_distribution_requires_unambiguous_cpu_version_and_null_cuda(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "torch"
            root.mkdir()
            origin = root / "__init__.py"
            origin.write_text("", encoding="utf-8")
            version = root / "version.py"
            package = SimpleNamespace(locate_file=lambda _name: origin)
            with patch("importlib.metadata.distribution", return_value=package), \
                 patch("importlib.util.find_spec", return_value=SimpleNamespace(origin=str(origin))):
                version.write_text("__version__ = '2.15+cpu'\ncuda: object = None\n", encoding="utf-8")
                self.assertTrue(stt._torch_distribution_is_cpu_only())
                version.write_text("__version__ = '2.15+cu128'\ncuda = '12.8'\n", encoding="utf-8")
                self.assertFalse(stt._torch_distribution_is_cpu_only())
                version.write_text("__version__ = '2.15+cpu'\ncuda = None\ncuda = '12.8'\n", encoding="utf-8")
                self.assertFalse(stt._torch_distribution_is_cpu_only())
                version.write_text("__version__ = '2.15+cpu'\ncuda = None\nexec('cuda = 1')\n", encoding="utf-8")
                self.assertFalse(stt._torch_distribution_is_cpu_only())

    def test_first_pcm_request_lazily_initializes_under_a_lease(self):
        self.add_whisper_profile()
        active_during_load = []

        def load(lease, _size):
            active_during_load.append(lease.active)
            return _FakeWhisperModel()

        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._estimate_beam_size", return_value=1), \
             patch("core.stt._get_model", side_effect=load) as load_model:
            self.assertEqual(stt.transcribe_pcm(b"\0" * 3200), "recognized command")
        load_model.assert_called_once()
        self.assertEqual(active_during_load, [True])
        self.assertEqual(self.manager.active_lease_count, 0)
        self.assertEqual(stt.get_stt_status()["state"], stt.STTState.READY.value)

    def test_uncharacterized_model_is_not_loaded(self):
        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._get_model") as load:
            self.assertEqual(stt.transcribe_pcm(b"\0" * 3200), "")
        load.assert_not_called()
        self.assertEqual(self.manager.active_lease_count, 0)
        self.assertEqual(stt.get_stt_status()["state"], stt.STTState.UNAVAILABLE.value)
        self.assertIn("uncharacterized", stt.get_stt_status()["reason"])

    def test_insufficient_physical_headroom_denies_before_model_load(self):
        self.add_whisper_profile(peak=3 * 1024 * 1024, reserve=512 * 1024)
        self.snapshot = ResourceSnapshot(
            2, .01, 0, MemoryPressure.NORMAL, 0, 10_000_000, 10_000_000,
        )
        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._get_model") as load:
            self.assertEqual(stt.transcribe_pcm(b"\0" * 3200), "")
        load.assert_not_called()
        self.assertIn("physical memory", stt.get_stt_status()["reason"])

    def test_model_load_failure_releases_lease_and_is_reported(self):
        self.add_whisper_profile()
        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._get_model", side_effect=RuntimeError("controlled loader failure")):
            self.assertEqual(stt.transcribe_pcm(b"\0" * 3200), "")
        self.assertEqual(self.manager.active_lease_count, 0)
        self.assertEqual(stt.get_stt_status()["state"], stt.STTState.UNAVAILABLE.value)
        self.assertIn("model initialization failed", stt.get_stt_status()["reason"])
        self.assertIn("Vosk fallback unavailable", stt.get_stt_status()["reason"])

    def test_cancellation_after_load_releases_lease_without_inference(self):
        self.add_whisper_profile()
        cancel = threading.Event()

        def load_then_cancel(lease, _size):
            self.assertTrue(lease.active)
            cancel.set()
            return _FakeWhisperModel()

        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._estimate_beam_size") as estimate, \
             patch("core.stt._get_model", side_effect=load_then_cancel):
            self.assertEqual(stt.transcribe_pcm(b"\0" * 3200, cancel_event=cancel), "")
        estimate.assert_not_called()
        self.assertEqual(self.manager.active_lease_count, 0)
        self.assertEqual(stt.get_stt_status()["state"], stt.STTState.CANCELLED.value)

    def test_concurrent_pcm_requests_do_not_duplicate_loads(self):
        self.add_whisper_profile()
        load_started = threading.Event()
        allow_load_finish = threading.Event()
        load_calls = []
        results = []

        def loader(lease, _size):
            load_calls.append(lease.lease_id)
            load_started.set()
            allow_load_finish.wait(2)
            return _FakeWhisperModel()

        def run_request():
            results.append(stt.transcribe_pcm(b"\0" * 3200))

        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._estimate_beam_size", return_value=1), \
             patch("core.stt._get_model", side_effect=loader):
            first = threading.Thread(target=run_request)
            first.start()
            self.assertTrue(load_started.wait(2))
            second = threading.Thread(target=run_request)
            second.start()
            second.join(2)
            allow_load_finish.set()
            first.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(load_calls), 1)
        self.assertIn("recognized command", results)
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_vosk_fallback_is_preserved_and_has_its_own_admission(self):
        self.add_whisper_profile()
        self.add_vosk_profile()
        fake_vosk = ModuleType("vosk")
        fake_vosk.SetLogLevel = lambda _level: None
        fake_vosk.Model = lambda **_kwargs: object()
        fake_vosk.KaldiRecognizer = _FakeVoskRecognizer
        with patch("core.stt.get_resource_manager", return_value=self.manager), \
             patch("core.stt._get_model", return_value=None), \
             patch("tempfile.NamedTemporaryFile", side_effect=AssertionError("command PCM reached disk")), \
             patch.dict(sys.modules, {"vosk": fake_vosk}):
            text = stt.transcribe_pcm(b"\0" * 3200)
        self.assertEqual(text, "vosk fallback")
        self.assertEqual(stt.get_stt_status()["provider"], "vosk")
        self.assertEqual(stt.get_stt_status()["state"], stt.STTState.DEGRADED.value)
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_wake_detector_and_vosk_stt_create_separate_model_instances(self):
        self.add_vosk_profile()
        created_models = []

        def create_model(**kwargs):
            created_models.append((kwargs, object()))
            return created_models[-1][1]

        fake_vosk = ModuleType("vosk")
        fake_vosk.SetLogLevel = lambda _level: None
        fake_vosk.Model = create_model
        fake_vosk.KaldiRecognizer = _FakeVoskRecognizer

        class Stream:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        fake_audio = ModuleType("sounddevice")
        fake_audio.RawInputStream = lambda **_kwargs: Stream()

        class Bus:
            def on(self, *_args):
                pass

        from core.wake_word import WakeWordDetector
        detector = WakeWordDetector(Bus())
        detector._running = False
        stt._vosk_model = None
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            path = tmp.name
        try:
            with wave.open(path, "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(16000)
                audio.writeframes(b"\0\0" * 1600)
            with patch.dict(sys.modules, {"vosk": fake_vosk, "sounddevice": fake_audio}), \
                 patch("core.stt.get_resource_manager", return_value=self.manager):
                detector._listen_vosk()
                stt._vosk_fallback_file(path)
        finally:
            import os
            os.unlink(path)

        self.assertEqual(len(created_models), 2)
        self.assertEqual(set(created_models[0][0]), {"model_path"})
        self.assertTrue(created_models[0][0]["model_path"])
        self.assertEqual(created_models[1][0], {"lang": "en-us"})
        self.assertIsNot(created_models[0][1], created_models[1][1])
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_repeated_engine_startup_does_not_start_a_preload_worker(self):
        class UI:
            def set_state(self, *_args, **_kwargs):
                pass

        fake_sounddevice = ModuleType("sounddevice")
        with patch.dict(sys.modules, {"sounddevice": fake_sounddevice}), \
             patch("httpx.get", return_value=SimpleNamespace(status_code=200, json=lambda: {"models": []})), \
             patch("core.stt._get_model") as load:
            from core.engine import JarvisEngine
            engine = object.__new__(JarvisEngine)
            engine.ui = UI()
            engine._voice_loop = AsyncMock()
            for _ in range(5):
                asyncio.run(engine.run())
        load.assert_not_called()
        self.assertFalse(any(thread.name == "stt-preload" for thread in threading.enumerate()))


if __name__ == "__main__":
    unittest.main()

