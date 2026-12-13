from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from core import conversation_ports, windows_speech


class WindowsSpeechTests(unittest.TestCase):
    def test_native_failure_before_playback_uses_legacy_once(self):
        calls = []

        def legacy(_text, path, *, female_only):
            self.assertTrue(female_only)
            path.write_bytes(b"legacy")
            calls.append(path)

        with patch.object(windows_speech, "available", return_value=True), \
                patch.object(windows_speech, "synthesize", side_effect=windows_speech.NativeSpeechUnavailable), \
                patch.object(conversation_ports, "write_windows_speech", side_effect=legacy), \
                patch.object(conversation_ports, "_play_wav") as play:
            conversation_ports.play_windows_runtime("reply", Event(), Mock(), female_only=True)
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].exists())
        play.assert_called_once()

    def test_native_cancellation_does_not_fall_back_or_play(self):
        with patch.object(windows_speech, "available", return_value=True), \
                patch.object(windows_speech, "synthesize", side_effect=InterruptedError), \
                patch.object(conversation_ports, "write_windows_speech") as legacy, \
                patch.object(conversation_ports, "_play_wav") as play, self.assertRaises(InterruptedError):
            conversation_ports.play_windows_runtime("reply", Event(), Mock())
        legacy.assert_not_called()
        play.assert_not_called()

    def test_native_launch_error_uses_legacy_output(self):
        def legacy(_text, path):
            path.write_bytes(b"legacy")

        with patch.object(windows_speech, "available", return_value=True), \
                patch.object(windows_speech, "synthesize", side_effect=OSError("worker unavailable")), \
                patch.object(conversation_ports, "write_windows_speech", side_effect=legacy) as write, \
                patch.object(conversation_ports, "_play_wav") as play:
            conversation_ports.play_windows_runtime("reply", Event(), Mock())
        write.assert_called_once()
        play.assert_called_once()

    @unittest.skipUnless(hasattr(subprocess, "CREATE_NO_WINDOW"), "Windows helper process")
    def test_pre_playback_cancellation_reaps_the_child_and_removes_partial_audio(self):
        cancel = Event()
        child = Mock(returncode=None)

        def wait(timeout):
            if not cancel.is_set():
                cancel.set()
                raise subprocess.TimeoutExpired("WinRT", timeout)
            child.returncode = 1

        child.poll.side_effect = lambda: child.returncode
        child.wait.side_effect = wait
        with TemporaryDirectory() as directory, patch.object(subprocess, "Popen", return_value=child):
            target = Path(directory) / "reply.wav"
            with self.assertRaises(InterruptedError):
                windows_speech.synthesize("reply", target, cancel=cancel)
            self.assertFalse(target.exists())
        child.kill.assert_called_once_with()
        self.assertIsNotNone(child.returncode)

    @unittest.skipUnless(hasattr(subprocess, "CREATE_NO_WINDOW"), "Windows helper process")
    def test_invalid_wav_is_removed_before_legacy_can_reuse_the_path(self):
        with TemporaryDirectory() as directory, patch.object(subprocess, "Popen", return_value=Mock(returncode=0, **{"poll.return_value": 0})):
            target = Path(directory) / "reply.wav"
            with self.assertRaises(windows_speech.NativeSpeechUnavailable):
                windows_speech.synthesize("reply", target)
            self.assertFalse(target.exists())
