import json
import subprocess
import unittest
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.desktop_tools import AppObservation, ChatOrigin, DesktopTools, observe_foreground_app
from core.intent_router import IntentRouter


class DesktopToolsTests(unittest.TestCase):
    def test_chat_focus_uses_verified_previous_window_and_rejects_reused_handle(self):
        rows = [
            {"hwnd": 12, "pid": 3, "created": 9., "app": "Other", "title": "Unrelated", "minimized": False, "maximized": False},
            {"hwnd": 21, "pid": 4, "created": 5., "app": "VS Code", "title": "Editor", "minimized": False, "maximized": False},
        ]
        origin = ChatOrigin(21, 4, 5., monotonic())
        tools = DesktopTools(Mock(), Mock(), Mock(), chat_origin=lambda: origin)
        with (
            patch("core.desktop_tools._windows", return_value=rows),
            patch("win32gui.GetForegroundWindow", return_value=80) as focus,
            patch("win32process.GetWindowThreadProcessId", return_value=(2, 10)),
            patch("core.desktop_tools.os.getpid", return_value=10),
        ):
            self.assertIn("Foreground window before chat: VS Code", tools.handle("active", "", Event()))
            rows[1]["created"] = 17.
            self.assertIn("don’t have a recent, verified window", tools.handle("active", "", Event()))
            rows[1]["created"] = 5.
            origin = ChatOrigin(21, 4, 5., monotonic() - 9.)
            self.assertIn("don’t have a recent, verified window", tools.handle("active", "", Event()))
            focus.side_effect = [80, 12]
            self.assertEqual(tools.handle("active", "", Event()), "Foreground focus changed during the check.")

    def setUp(self):
        self.tools = DesktopTools(SimpleNamespace(set_state=Mock()), Mock(), Mock())

    def test_current_foreground_must_keep_the_enumerated_process_identity(self):
        window = {"hwnd": 12, "pid": 3, "created": 9., "app": "Other", "title": "Editor",
                  "minimized": False, "maximized": False}
        with (
            patch("core.desktop_tools._windows", return_value=[window]),
            patch("win32gui.GetForegroundWindow", return_value=12),
            patch("win32process.GetWindowThreadProcessId", return_value=(2, 3)),
            patch("psutil.Process") as process,
        ):
            process.return_value.create_time.side_effect = [9., 10.]
            self.assertIn("Active window: Other", self.tools.handle("active", "", Event()))
            self.assertIn("changed identity", self.tools.handle("active", "", Event()))

    def test_unnamed_uia_action_never_guesses_from_window_order(self):
        unrelated = {"hwnd": 12, "pid": 3, "created": 9., "app": "Edge", "minimized": False}
        prior = {"hwnd": 21, "pid": 4, "created": 5., "app": "VS Code", "minimized": False}
        origin = ChatOrigin(21, 4, 5., monotonic())
        tools = DesktopTools(SimpleNamespace(set_state=Mock()), Mock(), Mock(), chat_origin=lambda: origin)
        with (
            patch("core.desktop_tools._windows", return_value=[unrelated, prior]),
            patch("win32gui.GetForegroundWindow", return_value=80),
            patch("win32process.GetWindowThreadProcessId", return_value=(1, 10)),
            patch("core.desktop_tools.os.getpid", return_value=10),
            patch("actions.desktop_accessibility.request_uia", return_value={"status": "ok", "items": ["Editor"]}) as uia,
            patch.object(tools, "_execute") as execute,
        ):
            self.assertIn("Accessible controls in VS Code", tools.handle("inspect_ui", "", Event()))
            uia.assert_called_once_with(prior, "inspect")
            origin = ChatOrigin(21, 4, 5., monotonic() - 9.)
            self.assertIn("Which visible window", tools.handle("scroll_down", "", Event()))
            execute.assert_not_called()

    def test_recent_app_is_retained_only_while_jarvis_owns_stable_focus(self):
        prior = AppObservation("Edge", monotonic())
        with (
            patch("win32gui.GetForegroundWindow", return_value=42) as foreground,
            patch("win32process.GetWindowThreadProcessId", return_value=(1, 31)) as owner,
            patch("core.desktop_tools.os.getpid", return_value=31),
            patch("core.world_state.get_world_state", return_value=None),
            patch("psutil.Process", return_value=SimpleNamespace(name=lambda: "unregistered.exe")) as process,
        ):
            self.assertIs(observe_foreground_app(prior), prior)
            process.assert_not_called()
            owner.return_value = (1, 32)
            self.assertIsNone(observe_foreground_app(prior))
            owner.return_value = (1, 31)
            foreground.side_effect = [42, 43]
            self.assertIsNone(observe_foreground_app(prior))

    def test_natural_variations_distinguish_playback_from_writing(self):
        router = IntentRouter()
        for phrase, expected in {
            "Resume my song": ("play", ""),
            "Could you open Spotify and resume the song please?": ("open_play", "spotify"),
            "Pause the music on Spotify": ("pause", "spotify"),
            "Help me write a song": None,
            "Resume writing my song": None,
            "Switch to the Notepad window": ("focus", "notepad window"),
            "What app am I using?": ("active", ""),
            "Open Spotify and resume the song in VLC": ("unsupported", ""),
            "Inspect visible controls in Notepad": ("inspect_ui", "notepad"),
            "Scroll down in my editor": ("scroll_down", "my editor"),
            "Please take a step forward 6 cm": ("body_stance", "step-forward 6"),
            "Step right": ("body_stance", "step-right 2"),
            "Stop moving": ("body_stance", "stop-steps"),
        }.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(router.route_desktop(phrase), expected)

    def test_denied_ambiguous_unknown_and_already_playing_never_dispatch(self):
        cases = [
            ({"status": "access_denied"}, "unavailable"),
            ({"status": "ok", "sessions": [{"source": "Spotify.exe", "state": "Playing"},
                                          {"source": "Chrome.exe", "state": "Paused"}]}, "More than one"),
            ({"status": "ok", "sessions": [{"source": "Spotify.exe", "state": "Changing"}]}, "state is unknown"),
            ({"status": "ok", "sessions": [{"source": "Spotify.exe", "state": "Playing"}]}, "already playing"),
        ]
        for listing, response in cases:
            with self.subTest(listing=listing), patch("actions.media_session.media_request", return_value=listing) as media, \
                 patch.object(self.tools, "_execute") as dispatch:
                self.assertIn(response, self.tools.handle("play", "", Event()))
                media.assert_called_once_with("list")
                dispatch.assert_not_called()

    def test_media_requires_matching_state_after_play_request(self):
        listing = {"status": "ok", "sessions": [{"source": "Spotify.exe", "state": "Paused"}]}
        with patch("actions.media_session.media_request", side_effect=[
            listing, {"status": "confirmed", "state": "Paused"},
        ]) as media, patch.object(self.tools, "_execute", side_effect=lambda _op, _params, _label, invoke, _cancel: invoke()) as dispatch:
            result = self.tools.handle("play", "spotify", Event())
        self.assertFalse(result.confirmed)
        self.assertEqual(dispatch.call_args.args[1], {"action": "play", "source": "Spotify.exe"})
        self.assertEqual(media.call_args.args, ("play", "Spotify.exe"))

    def test_media_ui_fallback_requires_one_window_and_verified_accessible_state(self):
        window = {"hwnd": 42, "pid": 3, "created": 123.0, "app": "Spotify"}
        with patch("actions.media_session.media_request", return_value={"status": "access_denied"}), \
             patch.object(self.tools, "_select_window", return_value=window), \
             patch("actions.desktop_accessibility.request_uia", side_effect=[
                 {"status": "ok", "state": "Paused", "control": [42, 1]},
                 {"status": "confirmed", "state": "Playing"},
             ]) as uia, patch.object(self.tools, "_execute", side_effect=lambda _op, _params, _label, invoke, _cancel: invoke()) as execute:
            result = self.tools.handle("play", "spotify", Event())
        self.assertTrue(result.confirmed)
        self.assertEqual(execute.call_args.args[0], "desktop_media")
        self.assertEqual(uia.call_args.kwargs, {"action": "play", "control": [42, 1]})

    def test_accessible_label_without_resume_or_pause_proves_no_playback_state(self):
        from actions.desktop_accessibility import _media_button

        button = SimpleNamespace(ControlTypeName="ButtonControl", IsEnabled=True, IsOffscreen=False, Name="Play")
        self.assertEqual(_media_button([button]), (None, None))

    def test_windows_media_request_is_bounded_and_payload_is_not_script_text(self):
        from actions.media_session import media_request

        source = "Spotify.exe'; Stop-Process"
        with patch("actions.media_session.subprocess.run", side_effect=subprocess.TimeoutExpired([], 8)) as run:
            self.assertEqual(media_request("play", source), {"status": "timeout"})
        args, options = run.call_args
        self.assertNotIn(source, " ".join(args[0]))
        self.assertEqual(json.loads(options["input"]), {"action": "play", "source": source})
        self.assertEqual(options["timeout"], 8)

    def test_volume_set_readback_requires_exact_requested_level(self):
        volume = Mock()
        volume.GetMasterVolumeLevelScalar.side_effect = [.4, .28]
        device = SimpleNamespace(id="local-test-device", EndpointVolume=volume)
        with patch("pycaw.pycaw.AudioUtilities.GetSpeakers", return_value=device), \
             patch.object(self.tools, "_execute", side_effect=lambda _op, _params, _label, invoke, _cancel: invoke()) as dispatch:
            result = self.tools.handle("volume_set", "30", Event())
        volume.SetMasterVolumeLevelScalar.assert_called_once_with(.30, None)
        self.assertEqual(dispatch.call_args.args[1]["device"], device.id)
        self.assertFalse(result.confirmed)
