import json
import io
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from PyQt6.QtCore import Qt, QThread, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton

from core.conversation_ports import SpeechOutputError
from core.task_store import SQLiteTaskStore


class DesktopMvpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["jarvis-desktop-test"])

    def test_foreground_query_uses_the_verified_window_before_chat_takes_focus(self):
        from time import monotonic
        from core.desktop_tools import ChatOrigin

        windows = [
            {"hwnd": 10, "pid": 20, "created": 1., "app": "Other", "title": "Other",
             "minimized": False, "maximized": False},
            {"hwnd": 11, "pid": 21, "created": 2., "app": "Notepad", "title": "Draft",
             "minimized": False, "maximized": False},
        ]
        origin = ChatOrigin(11, 21, 2., monotonic())

        def exercise(panel, _island):
            panel.speak.setChecked(False)
            panel.share.setChecked(True)
            self._send(panel, "What app am I using?")
            yield
            self.assertIn("Foreground window before chat: Notepad", panel.transcript.toPlainText())

        with (
            patch("ui.desktop_mvp.observe_chat_origin", return_value=origin),
            patch("core.desktop_tools._windows", return_value=windows),
            patch("win32gui.GetForegroundWindow", return_value=90),
            patch("win32process.GetWindowThreadProcessId", return_value=(1, os.getpid())),
            patch("ui.desktop_mvp.configured_groq_reply", side_effect=AssertionError("foreground query must be local")),
        ):
            self._launch(exercise, lambda *_: None)

    def test_avatar_denial_keeps_portrait_primary_and_answers_status_locally(self):
        from core.avatar_asset import LIVE_AVATAR
        from core.resource_manager import MemoryPressure

        def exercise(panel, island):
            avatar = island._avatar_controller
            self.assertEqual(avatar._path, LIVE_AVATAR)
            self.assertTrue(avatar._live_pose)
            self.assertFalse(avatar._static_pose)
            self.assertIsNone(avatar.view)
            self.assertTrue(avatar.status().portrait_visible)
            self.assertFalse(panel.isVisible())
            self.assertFalse(avatar.status().renderer_active)
            QTest.mouseClick(avatar._portrait, Qt.MouseButton.LeftButton)
            self.assertTrue(panel.isVisible())
            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            self._send(panel, "Where is Black Prince?")
            yield
            answer = panel.transcript.toPlainText()
            self.assertIn("high memory pressure", answer)
            self.assertIn("portrait is visible", answer)
            self.assertIn("checks every 5 seconds", answer)

        manager = SimpleNamespace(sample=lambda: SimpleNamespace(pressure=MemoryPressure.HIGH))
        with patch("ui.desktop_mvp.configured_groq_reply", side_effect=AssertionError("status should be local")), \
             patch("ui.avatar.get_resource_manager", return_value=manager), \
             patch("ui.avatar.AvatarController._show_view", side_effect=AssertionError("admission bypass")) as show:
            self._launch(exercise, lambda *_: None, argv=("--avatar",), allow_hidden=True)
        show.assert_not_called()

    def test_retired_or_missing_avatar_uses_chat(self):
        from core.resource_manager import MemoryPressure

        manager = SimpleNamespace(sample=lambda: SimpleNamespace(pressure=MemoryPressure.NORMAL))
        fixture = Path(__file__).with_name("fixtures") / "development.vrm"
        for asset, message in ((fixture, "reserved for internal regression tests"),
                               (fixture.with_name("missing.vrm"), "Companion unavailable")):
            with self.subTest(asset=asset):
                def exercise(panel, island):
                    self.assertIsNone(island._avatar_controller.view)
                    self.assertIn(message, panel.transcript.toPlainText())
                    yield

                with patch("ui.avatar.get_resource_manager", return_value=manager):
                    self._launch(exercise, lambda *_: None, argv=("--avatar-file", str(asset)))

    def test_hands_free_is_enabled_before_first_renderer_admission(self):
        from core.resource_manager import MemoryPressure

        startup = []

        def enable_wake(enabled):
            startup.append(("wake", enabled))

        def sample():
            startup.append(("renderer", None))
            return SimpleNamespace(pressure=MemoryPressure.HIGH)

        def exercise(panel, island):
            self.assertTrue(panel.wake.isChecked())
            self.assertFalse(island._avatar_controller.status().renderer_active)
            self.assertEqual(startup[:2], [("wake", True), ("renderer", None)])
            yield

        with patch("ui.desktop_mvp.DesktopWake.set_enabled", side_effect=enable_wake), \
             patch("ui.avatar.get_resource_manager", return_value=SimpleNamespace(sample=sample)):
            self._launch(exercise, lambda *_: None, argv=("--avatar", "--hands-free"), allow_hidden=True)

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / "core/native/speech_vad.dll").is_file(),
                         "native speech detector has not been built")
    def test_qt_voice_turn_uses_native_boundary_detector(self):
        from array import array
        from math import sin
        from core.native_speech_vad import speech_bounds
        from core.speech_input import SpeechResult

        pcm = array("h", (int(1800*sin(i*.071)) if 22400 <= i < 70400 else 0
                          for i in range(96000))).tobytes()
        audio = SimpleNamespace(query_devices=lambda *_a, **_k: {"name": "test microphone"},
                                check_input_settings=lambda **_k: None, PortAudioError=RuntimeError)

        def exercise(panel, _island):
            panel.speak.setChecked(False)
            panel.talk.click()
            yield
            self.assertIn("You (voice): what can you do", panel.transcript.toPlainText())
            self.assertIn("Windows media-session state", panel.transcript.toPlainText())

        with patch.dict(sys.modules, sounddevice=audio), \
             patch("core.speech_input.capture_with_ready", return_value=(pcm, {"frames_at_speak": 20000})), \
             patch("core.native_speech_vad.speech_bounds", wraps=speech_bounds) as bounds, \
             patch("core.desktop_conversation.local_speech", return_value=SpeechResult("what can you do", "ok")):
            self._launch(exercise, lambda *_: None)
        bounds.assert_called()

    def test_qt_startup_defers_renderer_until_wake_model_finishes(self):
        from core.resource_manager import ResourceManager, ResourceSnapshot, MemoryPressure

        manager = ResourceManager()
        manager.sample = lambda: ResourceSnapshot(4096, .5, 0, MemoryPressure.NORMAL,
                                                   commit_headroom_bytes=4 * 2**30)
        entered, finish, listening = threading.Event(), threading.Event(), threading.Event()

        def model(**_kwargs):
            entered.set()
            if not finish.wait(3):
                raise TimeoutError("test did not release model load")
            return object()

        def listen(service):
            service._set_listening(True)
            listening.set()
            service._stop.wait(2)
            return False

        def exercise(panel, island):
            avatar = island._avatar_controller
            self.assertTrue(entered.wait(2))
            self.assertTrue(manager.wake_start_pending)
            self.assertEqual(avatar.status().phase, "deferred")
            show.assert_not_called()
            finish.set()
            self.assertTrue(listening.wait(2))
            QTest.qWait(100)
            self.assertFalse(manager.wake_start_pending)
            show.assert_called_once()
            yield

        with patch("core.resource_manager.get_resource_manager", return_value=manager), \
             patch("ui.avatar.get_resource_manager", return_value=manager), \
             patch("core.desktop_wake.local_wake_model", return_value=Path("test-model")), \
             patch.dict(sys.modules, vosk=SimpleNamespace(Model=model)), \
             patch("core.desktop_wake.DesktopWake._listen", listen), \
             patch("ui.avatar.AvatarController._show_view", side_effect=ValueError("test renderer")) as show:
            try:
                self._launch(exercise, lambda *_: None, argv=("--avatar", "--hands-free"), allow_hidden=True)
            finally:
                finish.set()

    def test_real_qt_launch_context_battery_consent_and_shutdown(self):
        from core import providers

        requests, speech = [], []

        def post(url, *, headers, json, timeout):
            requests.append((url, json, timeout))
            reply = ("Hello. Let's talk about satellites." if len(requests) == 1
                     else "An orbit is a path around another object.")
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]},
                                  request=httpx.Request("POST", url))

        def speak(text, cancel, playback_started):
            playback_started()
            speech.append((text, threading.current_thread().name))

        def exercise(panel, island):
            self.assertTrue(panel.isVisible())
            self.assertFalse(panel.share.isChecked())
            panel.close()
            self.assertFalse(panel.isVisible())
            QTest.mouseClick(island, Qt.MouseButton.RightButton, pos=island._pill_rect().center().toPoint())
            self.assertTrue(panel.isVisible())

            self._send(panel, "Hello")
            yield
            self.assertIn("Enable Groq", panel.transcript.toPlainText())
            self.assertEqual(requests, [])

            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            self._send(panel, "Shutdown the computer")
            yield
            self.assertIn("outside this desktop build", panel.transcript.toPlainText())
            self.assertEqual(requests, [])
            panel.speak.setChecked(True)
            self._send(panel, "Tell me about satellites")
            yield
            panel.battery.click()
            yield
            self.assertRegex(panel.transcript.toPlainText(), r"Jarvis: (Battery: \d+%|No battery detected)")
            self._send(panel, "What is an orbit?")
            yield
            self.assertEqual(panel.status.text(), "Idle")
            self.assertIn("An orbit is a path", panel.transcript.toPlainText())

        with patch.object(providers, "_load_settings", return_value={"llm_provider": "groq", "llm_model": "test-model"}), \
             patch.object(providers, "_get_groq_key", return_value="fake-test-key"), patch("httpx.post", side_effect=post):
            evidence, memory = self._launch(exercise, speak)

        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0], ("SUCCEEDED", "PASSED", ["CONFIRMED"]))
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0][0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(requests[0][1]["model"], "test-model")
        history = json.loads(requests[1][1]["messages"][-1]["content"])
        self.assertEqual([turn["role"] for turn in history], ["user", "assistant", "user"])
        self.assertEqual([turn["text"] for turn in history], [
            "Tell me about satellites", "Hello. Let's talk about satellites.", "What is an orbit?",
        ])
        self.assertEqual([turn["content"] for turn in memory["conversations"]], [
            "Tell me about satellites", "Hello. Let's talk about satellites.",
            "What is an orbit?", "An orbit is a path around another object.",
        ])
        self.assertEqual(len(speech), 4)
        self.assertEqual({worker for _, worker in speech}, {"jarvis-desktop-turn"})

    def test_failures_cancel_and_playback_recover_in_the_same_qt_session(self):
        from core.conversation_ports import ReplyUnavailable

        def reply(history, cancel):
            content = history[-1]["parts"][0]["text"]
            if content == "Timeout":
                raise ReplyUnavailable("Test provider timed out.")
            if content == "Cancel me":
                cancel.wait(3)
                raise InterruptedError
            return "Test response."

        playback_open = threading.Event()
        playback_closed = threading.Event()
        observed = []

        def speak(text, cancel, playback_started):
            if not observed:
                observed.append("failure")
                raise SpeechOutputError("Test output device detached.")
            playback_started()
            playback_open.set()
            try:
                if cancel.wait(3):
                    raise InterruptedError
                raise AssertionError("Playback cancellation was not received")
            finally:
                playback_closed.set()

        def exercise(panel, island):
            panel.share.setChecked(True)
            self._send(panel, "Timeout")
            yield
            self.assertIn("Test provider timed out.", panel.transcript.toPlainText())
            self._send(panel, "Cancel me")
            self.assertTrue(panel.cancel.isEnabled())
            panel.cancel.click()
            yield
            self.assertIn("Turn cancelled.", panel.transcript.toPlainText())

            self._send(panel, "Try again")
            yield
            self.assertIn("Speech output unavailable.", panel.transcript.toPlainText())
            self._send(panel, "Read your response")
            yield "Speaking"
            self.assertTrue(playback_open.is_set())
            self.assertFalse(panel.talk.isEnabled())
            panel.cancel.click()
            yield
            self.assertTrue(playback_closed.is_set())
            self.assertEqual(panel.status.text(), "Idle")

        with patch("ui.desktop_mvp.configured_groq_reply", return_value=("test", reply)):
            evidence, memory = self._launch(exercise, speak)
        self.assertEqual(evidence, [])
        self.assertEqual([turn["content"] for turn in memory["conversations"] if turn["role"] == "user"],
                         ["Try again", "Read your response"])

    def test_chat_save_failure_preserves_previous_snapshot_and_recovers(self):
        replace = os.replace
        exchanges = []

        def reply(history, _cancel):
            exchanges.append([turn["parts"][0]["text"] for turn in history])
            return ("Saved first reply.", "Unsaved second reply.", "Saved third reply.")[len(exchanges) - 1]

        def exercise(panel, island):
            saved = Path(island._test_directory) / "desktop-mvp" / "memory.json"
            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            self._send(panel, "First question")
            yield
            previous = saved.read_bytes()

            def reject_snapshot(source, destination):
                if Path(destination) == saved:
                    raise PermissionError("simulated sharing violation")
                return replace(source, destination)

            with patch("core.memory.os.replace", side_effect=reject_snapshot):
                self._send(panel, "Second question")
                yield
                self.assertIn("Conversation history could not be saved", panel.transcript.toPlainText())
                self.assertIn("Unsaved second reply.", panel.transcript.toPlainText())
                self.assertEqual(saved.read_bytes(), previous)
                self.assertEqual(list(saved.parent.glob("memory-*.tmp")), [])
            self._send(panel, "Third question")
            yield
            self.assertIn("Saved third reply.", panel.transcript.toPlainText())

        with patch("ui.desktop_mvp.configured_groq_reply", return_value=("test", reply)):
            _, memory = self._launch(exercise, lambda *_: None)
        self.assertEqual([row["content"] for row in memory["conversations"]], [
            "First question", "Saved first reply.", "Second question", "Unsaved second reply.",
            "Third question", "Saved third reply.",
        ])
        self.assertEqual(exchanges[2][-3:], ["Second question", "Unsaved second reply.", "Third question"])

    def test_new_desktop_session_reads_saved_context_only_after_text_consent(self):
        exchanges = []

        def reply(history, _cancel):
            exchanges.append([turn["parts"][0]["text"] for turn in history])
            return "A contextual reply."

        def first_session(panel, _island):
            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            self._send(panel, "Tell me about satellites")
            yield
            self.assertIn("A contextual reply.", panel.transcript.toPlainText())

        def second_session(panel, _island):
            self.assertFalse(panel.share.isChecked())
            self.assertFalse(panel.share_audio.isChecked())
            panel.speak.setChecked(False)
            self._send(panel, "Can we continue?")
            yield
            self.assertEqual(len(exchanges), 1)
            panel.share.setChecked(True)
            self._send(panel, "What is an orbit?")
            yield

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("ui.desktop_mvp.configured_groq_reply", return_value=("test", reply)),
        ):
            self._launch(first_session, lambda *_: None, directory=directory)
            self._launch(second_session, lambda *_: None, directory=directory)
        self.assertEqual(exchanges, [
            ["Tell me about satellites"],
            ["Tell me about satellites", "A contextual reply.", "What is an orbit?"],
        ])

    def test_foreground_context_requires_separate_consent_and_expires(self):
        from time import monotonic
        from core.desktop_tools import AppObservation

        requests = []

        def reply(_prompt, *, model, system):
            requests.append(system)
            return "A contextual reply."

        def exercise(panel, _island):
            panel.speak.setChecked(False)
            panel.share.setChecked(True)
            self.assertFalse(panel.share_app.isChecked())
            self._send(panel, "Tell me about satellites")
            yield
            observation.assert_not_called()
            panel.share_app.setChecked(True)
            self._send(panel, "What is an orbit?")
            yield
            observation.return_value = AppObservation("Edge", monotonic() - 9.)
            self._send(panel, "What is a moon?")
            yield
            panel.share.setChecked(False)
            self.assertFalse(panel.share_app.isChecked())
            self._send(panel, "Tell me a joke")
            yield

        with (
            patch("core.providers._load_settings", return_value={"llm_provider": "groq", "llm_model": "test"}),
            patch("core.providers._get_groq_key", return_value="test-key"),
            patch("core.providers._groq_generate", side_effect=reply),
            patch("ui.desktop_mvp.observe_foreground_app", return_value=AppObservation("Edge", monotonic())) as observation,
        ):
            _, memory = self._launch(exercise, lambda *_: None)
        self.assertEqual(len(requests), 3)
        self.assertNotIn("foreground app", requests[0])
        self.assertIn("foreground app label is Edge.", requests[1])
        self.assertNotIn("foreground app", requests[2])
        self.assertNotIn("Edge", json.dumps(memory))

    def test_orderly_shutdown_retries_a_pending_conversation_save(self):
        replace = os.replace
        saves = []

        def replace_snapshot(source, destination):
            if Path(destination).name == "memory.json":
                saves.append(destination)
                if len(saves) == 1:
                    raise PermissionError("simulated temporary sharing violation")
            return replace(source, destination)

        def exercise(panel, island):
            panel.speak.setChecked(False)
            panel.share.setChecked(True)
            self._send(panel, "Tell me about satellites")
            yield
            self.assertIn("Conversation history could not be saved", panel.transcript.toPlainText())
            self.assertFalse((Path(island._test_directory) / "desktop-mvp/memory.json").exists())

        with (
            patch("ui.desktop_mvp.configured_groq_reply", return_value=("test", lambda *_: "A saved reply.")),
            patch("core.memory.os.replace", side_effect=replace_snapshot),
        ):
            _, memory = self._launch(exercise, lambda *_: None)
        self.assertEqual(len(saves), 2)
        self.assertEqual([row["content"] for row in memory["conversations"]],
                         ["Tell me about satellites", "A saved reply."])

    def test_compound_spotify_owner_request_verifies_target_without_popups(self):
        launched, calls = [], []
        row = {"app": "Spotify", "hwnd": 1, "title": "Spotify"}

        def media(action, source=""):
            calls.append((action, source))
            if action == "list":
                return {"status": "ok", "sessions": [
                    {"source": "Chrome.exe", "state": "Playing"}, {"source": "Spotify.exe", "state": "Paused"},
                ]}
            return {"status": "confirmed", "state": "Playing"}

        def exercise(panel, island):
            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            self._send(panel, "Could you open Spotify and resume the song please?")
            yield
            self.assertEqual(launched, ["Spotify"])
            self.assertIsNone(panel._approval)
            self.assertIn("Spotify is playing (verified by Windows)", panel.transcript.toPlainText())

        with patch("core.desktop_tools._windows", side_effect=lambda: [row] if launched else []), \
             patch("actions.app_launcher.open_registered_desktop_app", side_effect=launched.append), \
             patch("actions.media_session.media_request", side_effect=media), \
             patch("ui.desktop_mvp.configured_groq_reply", side_effect=AssertionError("unexpected provider call")):
            result, memory = self._launch(exercise, lambda *_: None)
        self.assertEqual(result, [("SUCCEEDED", "PASSED", ["CONFIRMED"])] * 2)
        self.assertEqual(memory["conversations"], [])
        self.assertEqual(calls, [("list", ""), ("play", "Spotify.exe")])

    def test_declined_window_close_cannot_invoke_desktop_action(self):
        row = {"app": "Notepad", "hwnd": 123, "title": "Notepad", "pid": 56, "created": 12.3}

        def exercise(panel, island):
            panel.speak.setChecked(False)
            self._send(panel, "Close Notepad")
            yield "Awaiting approval"
            panel._approval[1].button(QMessageBox.StandardButton.No).click()
            yield
            self.assertIn("desktop action was declined", panel.transcript.toPlainText())

        with patch("core.desktop_tools._windows", return_value=[row]), patch("win32gui.PostMessage") as close:
            result, _ = self._launch(exercise, lambda *_: None)
            close.assert_not_called()
        self.assertEqual(result, [("NEEDS_USER", "FAILED", [])])

    def test_voice_close_needs_exact_spoken_confirmation(self):
        from core.speech_input import SpeechResult, SpeechTurn

        row = {"app": "Notepad", "hwnd": 123, "title": "Notepad", "pid": 56, "created": 12.3}
        closed = []
        voices = []

        def capture(cancel, *, tell, finish_event=None, automatic=False):
            tell("SPEAK now.")
            if finish_event is not None:
                if not finish_event.wait(2):
                    raise InterruptedError
            else:
                self.assertTrue(automatic)
            return SpeechTurn(b"\0\0" * 16000)

        def speak(text, cancel, started):
            started()
            voices.append(text)

        def exercise(panel, island):
            panel.talk.click()
            yield "Talk ready"
            panel.talk.click()
            yield
            self.assertIsNone(panel._approval)
            self.assertEqual(len(closed), 1)
            self.assertIn("Closed Notepad", panel.transcript.toPlainText())

        def transcribe(turn, cancel):
            self.assertFalse(closed)
            return SpeechResult(next(spoken), "ok")

        spoken = iter(("Close Notepad", "yes", "confirm close"))
        with patch("core.desktop_conversation.record_microphone", side_effect=capture), \
             patch("core.desktop_conversation.local_speech", side_effect=transcribe), \
             patch("core.desktop_tools._windows", return_value=[row]), \
             patch("win32gui.PostMessage", side_effect=lambda *args: closed.append(args)), \
             patch("win32gui.IsWindow", side_effect=lambda _: not closed):
            evidence, _ = self._launch(exercise, speak)
        self.assertEqual(evidence, [("SUCCEEDED", "PASSED", ["CONFIRMED"])])
        self.assertTrue(any("Say confirm close to approve" in voice for voice in voices))

    def test_hands_free_turn_continues_after_playback_and_stops_on_spoken_cancel(self):
        from core.speech_input import SpeechResult, SpeechTurn

        timeline = []

        def capture(cancel, *, tell, automatic):
            self.assertTrue(automatic)
            timeline.append("captured")
            tell("SPEAK now.")
            return SpeechTurn(b"\0\0" * 16000)

        def speak(text, cancel, started):
            started()
            timeline.append("playback started")
            timeline.append("playback completed")

        def exercise(panel, island):
            panel.wake.setChecked(True)
            panel.wake_detected.emit()
            yield
            self.assertIn("You (voice): what can you do", panel.transcript.toPlainText())
            self.assertIn("Turn cancelled.", panel.transcript.toPlainText())
            self.assertEqual(panel.status.text(), "Idle")

        with patch("core.desktop_wake.DesktopWake._run", lambda wake: wake._stop.wait()), \
             patch("core.desktop_conversation.record_microphone", side_effect=capture), \
             patch("core.desktop_conversation.local_speech", return_value=SpeechResult(status="unavailable")), \
             patch("core.desktop_wake.DesktopWake.recognize_keywords", side_effect=["what can you do", "stop listening"]):
            evidence, memory = self._launch(exercise, speak)
        self.assertEqual(evidence, [])
        self.assertEqual(memory["conversations"], [])
        self.assertEqual(timeline, ["captured", "playback started", "playback completed", "captured"])

    def test_hands_free_output_failure_ends_the_automatic_turn(self):
        from core.speech_input import SpeechResult, SpeechTurn

        def speak(*_):
            raise SpeechOutputError("Test synthesis failed before playback.")

        def exercise(panel, _island):
            panel.wake.setChecked(True)
            panel.wake_detected.emit()
            yield
            self.assertIn("Test synthesis failed", panel.transcript.toPlainText())
            self.assertIn("I can check battery", panel.transcript.toPlainText())
            self.assertEqual(panel.status.text(), "Idle")

        with patch("core.desktop_wake.DesktopWake._run", lambda wake: wake._stop.wait()), \
             patch("core.desktop_conversation.record_microphone", return_value=SpeechTurn(b"\0\0" * 16000)) as capture, \
             patch("core.desktop_conversation.local_speech", return_value=SpeechResult("what can you do", "ok")):
            self._launch(exercise, speak)
        capture.assert_called_once()

    def test_push_to_talk_asks_separately_for_cloud_and_falls_back_to_text(self):
        from core.speech_input import SpeechResult, SpeechTurn

        audio = SpeechTurn(b"\0\0" * 16000)
        seen = []

        def capture(cancel, *, finish_event, tell):
            tell("READY. Stay quiet until SPEAK.")
            tell("SPEAK now.")
            if not finish_event.wait(2) or cancel.is_set():
                raise InterruptedError
            seen.append("captured")
            return audio

        def cloud(turn, cancel):
            self.assertEqual(turn, audio)
            self.assertFalse(cancel.is_set())
            seen.append("cloud")
            return SpeechResult("What can you do?", "ok")

        def exercise(panel, island):
            self.assertFalse(panel.share_audio.isChecked())
            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            panel.talk.click()
            yield "Talk ready"
            self.assertFalse(panel.send.isEnabled())
            self.assertEqual(seen, [])
            panel.talk.click()
            yield
            self.assertIn("You can type your request", panel.transcript.toPlainText())
            self.assertEqual(seen, ["captured"])

            panel.share_audio.setChecked(True)
            panel.talk.click()
            yield "Talk ready"
            self.assertEqual(seen, ["captured"])
            panel.talk.click()
            yield
            self.assertIn("You (voice): What can you do?", panel.transcript.toPlainText())
            self.assertIn("Windows media-session state", panel.transcript.toPlainText())

        with patch("core.desktop_conversation.record_microphone", side_effect=capture), \
             patch("core.desktop_conversation.local_speech", return_value=SpeechResult(status="unavailable")), \
             patch("ui.desktop_mvp.configured_groq_microphone_speech", return_value=("test", cloud)) as authorize, \
             patch("ui.desktop_mvp.configured_groq_reply", side_effect=AssertionError("unexpected provider call")):
            result, memory = self._launch(exercise, lambda *_: None)
            authorize.assert_called_once()
        self.assertEqual(seen, ["captured", "captured", "cloud"])
        self.assertEqual(result, [])
        self.assertEqual(memory["conversations"], [])

    def test_local_denial_uses_real_groq_adapter_only_after_audio_consent(self):
        import wave
        from core import groq_stt, providers
        from core.resource_manager import ResourceManager
        from core.speech_input import SpeechTurn

        audio = SpeechTurn(b"\x00\x40\x00\xc0" * 8000)

        def capture(cancel, *, finish_event, tell):
            tell("SPEAK now.")
            if not finish_event.wait(2) or cancel.is_set():
                raise InterruptedError
            return audio

        def exercise(panel, island):
            panel.speak.setChecked(False)
            panel.talk.click()
            yield "Talk ready"
            panel.talk.click()
            yield
            self.assertIn("model profile is uncharacterized", panel.transcript.toPlainText())
            self.assertIn("Groq microphone audio is off", panel.transcript.toPlainText())
            request.assert_not_called()
            panel.share_audio.setChecked(True)
            panel.talk.click()
            yield "Talk ready"
            panel.talk.click()
            yield
            self.assertIn("You (voice): What can you do?", panel.transcript.toPlainText())
            self.assertFalse(panel.share.isChecked())

        reply = httpx.Response(200, json={"text": "What can you do?"},
                               request=httpx.Request("POST", groq_stt.GROQ_TRANSCRIPTIONS_URL))
        with patch("core.desktop_conversation.record_microphone", side_effect=capture), \
             patch("core.stt.get_resource_manager", return_value=ResourceManager()), \
             patch.object(providers, "_load_settings", return_value={"groq_stt_model": "whisper-large-v3-turbo"}), \
             patch.object(providers, "_get_groq_key", return_value="fake-key"), \
             patch("httpx.post", return_value=reply) as request:
            self._launch(exercise, lambda *_: None)
        request.assert_called_once()
        self.assertEqual(request.call_args.args, (groq_stt.GROQ_TRANSCRIPTIONS_URL,))
        self.assertEqual(request.call_args.kwargs["data"]["model"], "whisper-large-v3-turbo")
        wav = request.call_args.kwargs["files"]["file"][1]
        with wave.open(io.BytesIO(wav), "rb") as encoded:
            self.assertEqual((encoded.getframerate(), encoded.getnchannels(), encoded.getsampwidth()), (16000, 1, 2))
            self.assertEqual(encoded.readframes(encoded.getnframes()), audio.pcm)

    def test_hidden_voice_failure_displays_recovery_without_enabling_cloud_audio(self):
        from core.speech_input import NoSpeechDetected

        def exercise(panel, island):
            panel.hide()
            self.assertTrue(panel._begin_voice(None))
            yield
            self.assertTrue(panel.isVisible())
            self.assertIn("No microphone command heard.", panel.transcript.toPlainText())
            self.assertFalse(panel.share_audio.isChecked())
            self.assertFalse(panel.cancel.isEnabled())

        with patch("core.desktop_conversation.record_microphone",
                   side_effect=NoSpeechDetected("No microphone command heard.")):
            self._launch(exercise, lambda *_: None)

    def test_screen_snapshot_stays_in_qt_and_out_of_cloud_history(self):
        from PIL import Image

        image = io.BytesIO()
        Image.new("RGB", (60, 40)).save(image, "JPEG")

        def exercise(panel, island):
            panel.share.setChecked(True)
            panel.speak.setChecked(False)
            self._send(panel, "Show me my screen")
            yield
            self.assertTrue(panel._screen_dialog.isVisible())
            self.assertIn("Primary-screen snapshot shown locally", panel.transcript.toPlainText())

        with patch("actions.screen_vision.capture_screen", return_value=image.getvalue()) as take, \
             patch("ui.desktop_mvp.configured_groq_reply", side_effect=AssertionError("unexpected provider call")):
            result, memory = self._launch(exercise, lambda *_: None)
            take.assert_called_once()
        self.assertEqual(result, [])
        self.assertEqual(memory["conversations"], [])

    def test_battery_verification_rejects_unusable_readings(self):
        from core.validator import Validator

        validator = Validator()
        for reading in ("Battery: 80% (on battery)", "Battery: 100% (plugged in)", "No battery detected (desktop PC)."):
            with self.subTest(reading=reading):
                self.assertTrue(validator.verify("system_control", {"action": "battery"}, reading, {}).success)
        for reading in ("Battery: 101% (on battery)", "Battery: N/A", "Done."):
            with self.subTest(reading=reading):
                self.assertFalse(validator.verify("system_control", {"action": "battery"}, reading, {}).success)

    @staticmethod
    def _send(panel, text):
        panel.input.setText(text)
        QTest.keyClick(panel.input, Qt.Key.Key_Return)

    def _launch(self, exercise, speak, *, timeout_ms=8000, directory=None, argv=(), allow_hidden=False):
        from main import main
        from ui import dynamic_island
        from ui.desktop_mvp import DesktopChat

        folder = tempfile.TemporaryDirectory() if directory is None else nullcontext(directory)
        with folder as directory, ExitStack() as mocks:
            path = Path(directory) / "tasks.sqlite3"
            store = SQLiteTaskStore(path)
            errors = []
            islands = []
            real_island = dynamic_island.DynamicIslandQt
            timer = QTimer()
            timer.setInterval(10)

            def make_island():
                island = real_island()
                island._test_directory = directory
                islands.append(island)
                progress = None
                waiting = None

                def step():
                    nonlocal progress, waiting
                    try:
                        panel = island.findChild(DesktopChat)
                        self.assertIs(QThread.currentThread(), self.app.thread())
                        if progress is None:
                            if panel is None or (not allow_hidden and not panel.isVisible()):
                                return
                            progress = exercise(panel, island)
                        elif waiting == "Talk ready" and not panel.talk.isEnabled():
                            return
                        elif waiting == "Awaiting approval" and panel._approval is None:
                            return
                        elif waiting == "Speaking" and panel.status.text() != waiting:
                            return
                        elif waiting is None and panel.cancel.isEnabled():
                            return
                        waiting = next(progress)
                    except StopIteration:
                        timer.stop()
                        next(button for button in panel.findChildren(QPushButton)
                             if button.text() == "Exit Jarvis").click()
                    except BaseException as exc:
                        errors.append(exc)
                        timer.stop()
                        island.destroy()

                timer.timeout.connect(step)
                timer.start()
                return island

            deadline = QTimer()
            deadline.setSingleShot(True)
            deadline.timeout.connect(lambda: self.app.exit(89))
            deadline.start(timeout_ms)
            for target, kwargs in (
                ("system.single_instance.ensure_single_instance", {"return_value": True}),
                ("ui.dynamic_island.DynamicIslandQt", {"side_effect": make_island}),
                ("ui.dynamic_island.POSITION_PATH", {"new": Path(directory) / "position.json"}),
                ("ui.desktop_mvp.default_task_store_path", {"return_value": path}),
                ("core.task_store.get_default_task_store", {"return_value": store}),
                ("core.engine._get_flogger", {"return_value": None}),
                ("ui.desktop_mvp.preferred_tts", {"return_value": speak}),
                ("main._has_api_key", {"side_effect": AssertionError("unexpected startup provider probe")}),
                ("main._launch_engine", {"side_effect": AssertionError("unexpected legacy engine startup")}),
                ("sys.argv", {"new": ["main.py", "--desktop-mvp", *argv]}),
            ):
                mocks.enter_context(patch(target, **kwargs))
            try:
                code = main()
            finally:
                deadline.stop()
                timer.stop()
                for island in islands:
                    island.deleteLater()
            if errors:
                raise errors[0]
            self.assertEqual(code, 0)
            snapshot = islands[0]._runtime_shutdown_snapshot
            self.assertTrue(snapshot["shutdown_complete"])
            self.assertEqual(snapshot["services"]["event_bus"]["service_health"]["active_workers"], 0)
            self.assertFalse(snapshot["services"]["desktop_conversation"]["service_health"]["worker_alive"])
            self.assertFalse(snapshot["services"]["desktop_wake"]["service_health"]["worker_alive"])
            self.assertFalse(any(worker.name == "jarvis-desktop-turn" for worker in threading.enumerate()))
            with closing(sqlite3.connect(path)) as connection:
                task_ids = [row[0] for row in connection.execute("SELECT task_id FROM tasks")]
            for task_id in task_ids:
                actions = store.list_external_actions(task_id)
                for action in actions:
                    if action.approval_ref:
                        approval = store.get_approval_request(action.approval_ref)
                        self.assertEqual(approval.state, "CONSUMED")
                        self.assertIn(approval.decision_source, {"trusted_desktop_panel", "trusted_voice_handler"})
                        self.assertEqual(approval.action_id, action.action_id)
                        self.assertEqual(approval.request_digest, action.request_digest)
                if not actions:
                    self.assertTrue(all(item.state in {"DENIED", "CANCELLED"}
                                        for item in store.list_approval_history(task_id)))
            evidence = [(store.get_task(task_id).lifecycle_state.value,
                         store.get_task_verification_status(task_id).value,
                         [action.status.value for action in store.list_external_actions(task_id)])
                        for task_id in task_ids]
            saved = Path(directory) / "desktop-mvp" / "memory.json"
            memory = json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else {"conversations": []}
            from core.events import EventBus
            from core.memory import ContextMemory

            reloaded = ContextMemory(memory_dir=Path(directory) / "desktop-mvp", bus=EventBus())
            self.assertEqual(
                [item["parts"][0]["text"] for item in reloaded.get_conversation_history()],
                [item["content"] for item in memory["conversations"]],
            )
            return evidence, memory


if __name__ == "__main__":
    unittest.main()
