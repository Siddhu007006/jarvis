import sys
import unittest
from unittest.mock import patch

from PIL import Image
import httpx

from core.resource_manager import (
    AdmissionRequest, MemoryPressure, ModelResourceProfile, ResourceManager,
    ResourceSnapshot,
)
from core import providers
from screen.vision import VisionEngine


class Bus:
    def __init__(self):
        self.callbacks = {}

    def on(self, event, callback):
        self.callbacks[event] = callback

    def emit(self, event, data):
        callback = self.callbacks.get(event)
        if callback:
            callback(data)


class VisionLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (8, 8), "blue")

    def _manager(self, pressure=MemoryPressure.NORMAL):
        manager = ResourceManager()
        manager.register_model_profile(ModelResourceProfile(
            "vision", "moondream", 1, 1, "test-fixture",
        ))
        manager.register_model_profile(ModelResourceProfile(
            "stt", "faster-whisper:base", 1, 1, "test-fixture",
        ))
        manager.sample = lambda: ResourceSnapshot(
            5000, .4, 5, pressure, 0, 10000, 10000,
        )
        return manager

    def test_constructor_does_not_import_transformers_or_load_model(self):
        sys.modules.pop("transformers", None)
        engine = VisionEngine(Bus())
        self.assertTrue(engine.is_ready)
        self.assertNotIn("transformers", sys.modules)

    def test_ollama_description_uses_configured_model_and_unloads(self):
        with patch.object(providers, "_load_settings", return_value={
            "vision_provider": "ollama", "vision_model": "moondream:test",
            "vision_timeout_seconds": 12,
        }), patch.object(providers, "_ollama_generate", return_value="desk") as generate:
            self.assertEqual(providers.vision_describe(b"png", "describe"), "desk")
        self.assertEqual(generate.call_args.kwargs["model"], "moondream:test")
        self.assertEqual(generate.call_args.kwargs["keep_alive"], "0")
        self.assertEqual(generate.call_args.kwargs["timeout"], 12.0)

    def test_high_and_critical_pressure_defer_vision(self):
        for pressure in (MemoryPressure.HIGH, MemoryPressure.CRITICAL):
            manager = self._manager(pressure)
            engine = VisionEngine(Bus())
            with patch("core.resource_manager.get_resource_manager", return_value=manager):
                result = engine._describe(self.image, "describe")
            self.assertIn("temporarily deferred", result)

    def test_provider_unavailable_is_recoverable(self):
        manager = self._manager()
        engine = VisionEngine(Bus())
        with patch("core.resource_manager.get_resource_manager", return_value=manager), \
             patch("core.providers.vision_describe", side_effect=ConnectionError("down")):
            result = engine._describe(self.image, "describe")
        self.assertIn("Ollama is not running", result)

    def test_timeout_and_missing_frame_are_recoverable(self):
        manager = self._manager()
        engine = VisionEngine(Bus())
        self.assertEqual(engine.ask("describe"), "No screen frame available yet.")
        with patch("core.resource_manager.get_resource_manager", return_value=manager), \
             patch("core.providers.vision_describe", side_effect=httpx.ReadTimeout("slow")):
            self.assertIn("timed out", engine._describe(self.image, "describe"))

    def test_stt_owner_blocks_concurrent_vision(self):
        manager = self._manager()
        decision = manager.request_admission(AdmissionRequest(
            task_id="stt-task", workload="stt", model_id="faster-whisper:base",
        ))
        self.assertTrue(decision.admitted)
        with patch("core.resource_manager.get_resource_manager", return_value=manager):
            self.assertIn("temporarily deferred", VisionEngine(Bus())._describe(self.image, "describe"))
        decision.lease.release()


if __name__ == "__main__":
    unittest.main()
