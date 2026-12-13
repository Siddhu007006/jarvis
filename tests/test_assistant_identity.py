import json
import os
from pathlib import Path
import tempfile
import unittest
import sys
from contextlib import contextmanager
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch

from core import assistant_identity as identity

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class AssistantIdentityTests(unittest.TestCase):
    def test_current_default_is_jarvis_with_stable_identity(self):
        configured = identity.identity_from_mapping(json.loads(identity.CONFIG_PATH.read_text(encoding="utf-8")))
        self.assertEqual(configured.display_name, "Jarvis")
        self.assertEqual(configured.wake_word, "jarvis")
        self.assertEqual(configured.wake_phrases, ("jarvis", "hey jarvis", "okay jarvis"))
        self.assertEqual(configured.assistant_id, "mk37-assistant")

    def test_name_and_wake_settings_are_persistent_and_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.json"
            updated = identity.update_identity(
                display_name="Nova", name_aliases=["Novi"], wake_word="Computer",
                wake_aliases=["hey computer"], path=path,
            )
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(updated.assistant_id, "mk37-assistant")
            self.assertEqual(saved["display_name"], "Nova")
            self.assertEqual(saved["wake_word"], "Computer")
            self.assertEqual(updated.wake_phrases, ("computer", "hey computer"))
            self.assertIn("Stable assistant identity: mk37-assistant", identity.personalize_prompt("Jarvis, help" , updated))
            self.assertIn("You are Nova", identity.personalize_prompt("You are Jarvis", updated))

    def test_legacy_system_prompt_uses_configured_display_identity(self):
        changed = identity.identity_from_mapping({"display_name": "Nova", "wake_word": "Computer"})
        with patch("core.assistant_identity.get_identity", return_value=changed):
            from core.engine import _load_prompt
            prompt = _load_prompt()
        self.assertIn("You are Nova", prompt)
        self.assertIn("Wake phrase: Computer", prompt)
        self.assertNotIn("You are JARVIS", prompt)

    def test_desktop_labels_use_configured_identity(self):
        from PyQt6.QtWidgets import QApplication, QPushButton, QWidget
        from ui import desktop_mvp

        app = QApplication.instance() or QApplication(["assistant-identity-test"])
        identity_value = identity.identity_from_mapping({"display_name": "Nova", "wake_word": "Computer"})

        class Host(QWidget):
            def destroy(self):
                pass

        host = Host()
        with patch.object(desktop_mvp, "get_identity", return_value=identity_value):
            panel = desktop_mvp.DesktopChat(host, None)
        try:
            self.assertEqual(panel.windowTitle(), "Nova MK37")
            self.assertEqual(panel.input.placeholderText(), "Message Nova")
            self.assertEqual(panel.wake.text(), "Listen for “Computer”")
            self.assertIn("Exit Nova", [button.text() for button in panel.findChildren(QPushButton)])
            panel._append("Nova", "Hello")
            self.assertEqual(panel.transcript.toPlainText(), "Nova: Hello")
        finally:
            panel.close()
            host.close()
            app.processEvents()

    def test_invalid_identity_is_rejected(self):
        with self.assertRaises(ValueError):
            identity.identity_from_mapping({"display_name": "\n"})
        with self.assertRaises(ValueError):
            identity.identity_from_mapping({"assistant_id": "Changed ID"})
        with self.assertRaises(ValueError):
            identity.identity_from_mapping({"wake_model": {"provider": "unknown", "model_id": "x"}})

    def test_assistant_control_phrases_follow_configured_identity(self):
        from core.intent_router import IntentRouter
        changed = identity.identity_from_mapping({"display_name": "Nova", "name_aliases": ["Novi"],
                                                  "wake_word": "Computer", "wake_aliases": ["hey computer"]})
        with patch("core.assistant_identity.get_identity", return_value=changed):
            router = IntentRouter()
            self.assertEqual(router.route("computer sleep")["tool"], "sleep_jarvis")
            self.assertEqual(router.route("goodbye novi")["tool"], "shutdown_jarvis")

    def test_failed_replacement_model_rolls_back_and_loads_previous(self):
        from core.desktop_wake import DesktopWake
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "assistant_identity.json"
            data = dict(identity.DEFAULT_IDENTITY)
            data["wake_model"] = {"provider": "vosk", "model_id": "candidate", "path": "candidate", "manifest": {}}
            data["previous_wake_model"] = identity.DEFAULT_IDENTITY["wake_model"]
            config.write_text(json.dumps(data), encoding="utf-8")
            service = DesktopWake(Mock(), Lock(), lambda: True, Mock())
            service._identity = identity.identity_from_mapping(data)
            calls = []

            def model(*, model_path):
                calls.append(model_path)
                if model_path == "candidate":
                    raise RuntimeError("invalid model")
                return object()

            with patch.object(identity, "CONFIG_PATH", config), \
                 patch("core.desktop_wake.local_wake_model", side_effect=lambda spec: Path(spec["path"] or "previous")), \
                 patch.dict(sys.modules, vosk=SimpleNamespace(Model=model)):
                loaded = service._load_model()
            persisted = json.loads(config.read_text(encoding="utf-8"))
            self.assertIs(service._model, loaded)
            self.assertEqual(calls, ["candidate", "previous"])
            self.assertEqual(persisted["wake_model"]["model_id"], "vosk-small-en-us")
            self.assertIsNone(persisted["previous_wake_model"])

    def test_desktop_wake_uses_configured_aliases(self):
        from core.desktop_wake import DesktopWake
        service = DesktopWake(Mock(), Lock(), lambda: True, Mock())
        service._identity = identity.identity_from_mapping({"wake_word": "Nova", "wake_aliases": ["hello nova"]})
        service._stop = Event()
        service.set_enabled(True)
        grammar = []

        @contextmanager
        def stream(**kwargs):
            kwargs["callback"](b"\0\0", 1, None, None)
            yield

        recognizer = SimpleNamespace(AcceptWaveform=lambda _pcm: False,
                                     PartialResult=lambda: '{"partial":"hello nova"}')
        audio = SimpleNamespace(RawInputStream=stream, query_devices=lambda *_a, **_k: {"name": "mic"},
                                check_input_settings=Mock())
        with patch.dict(sys.modules, sounddevice=audio), \
             patch("core.desktop_wake.keyword_recognizer", side_effect=lambda _m, phrases: (grammar.append(phrases), recognizer)[1]):
            service._model = object()
            self.assertTrue(service._listen())
        self.assertEqual(grammar, [("nova", "hello nova")])

    def test_model_replacement_requires_exact_local_manifest_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "model"
            (root / "am").mkdir(parents=True)
            (root / "conf").mkdir()
            (root / "am" / "final.mdl").write_bytes(b"test model weights")
            (root / "conf" / "model.conf").write_text("sample-frequency=16000", encoding="ascii")
            path = Path(directory) / "identity.json"
            path.write_text(json.dumps(identity.DEFAULT_IDENTITY), encoding="utf-8")
            candidate = {"provider": "vosk", "model_id": "vosk-test-v2", "path": str(root),
                         "manifest": identity.build_model_manifest(root)}
            activated = identity.replace_wake_model(candidate, path=path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["wake_model"], activated)
            self.assertEqual(saved["previous_wake_model"]["model_id"], "vosk-small-en-us")
            identity.rollback_wake_model("vosk-test-v2", path=path)
            restored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(restored["wake_model"]["model_id"], "vosk-small-en-us")
            self.assertIsNone(restored["previous_wake_model"])
            (root / "am" / "final.mdl").write_bytes(b"changed weights")
            with self.assertRaises(ValueError):
                identity.replace_wake_model(candidate, path=path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["wake_model"]["model_id"],
                             "vosk-small-en-us")

    def test_manifest_mismatch_and_network_path_never_activate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "model"
            (root / "am").mkdir(parents=True)
            (root / "conf").mkdir()
            (root / "am" / "final.mdl").write_bytes(b"a")
            (root / "conf" / "model.conf").write_text("x", encoding="ascii")
            with self.assertRaises(ValueError):
                identity.validate_wake_model({"provider": "vosk", "model_id": "candidate", "path": str(root),
                                              "manifest": {"am/final.mdl": "0" * 64}})
            with self.assertRaises(ValueError):
                identity.identity_from_mapping({"wake_model": {"provider": "vosk", "model_id": "x",
                                                                  "path": "\\\\server\\share", "manifest": {}}})


if __name__ == "__main__":
    unittest.main()
