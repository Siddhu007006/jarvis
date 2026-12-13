"""Microphone comparison tests using synthetic PCM and a fake input stream."""

from contextlib import nullcontext
import io
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from benchmarks.stt_characterization import run_microphone_comparison as comparison
from core import microphone_capture


class MicrophoneComparisonTests(unittest.TestCase):
    def test_automatic_capture_ends_on_speech_and_trailing_silence_without_terminal_input(self):
        first, ready, finished = (threading.Event() for _ in range(3))
        lead = b"\0\0" * comparison.LEAD_FRAMES
        speech = struct.pack("<hh", -2000, 2000) * 1600
        tail = b"\0\0" * comparison.RATE
        callback = None

        def stream(**options):
            nonlocal callback
            callback = options["callback"]
            callback(b"\0\0", 1, None, None)
            return nullcontext()

        def lead_wait(timeout):
            callback(lead, len(lead) // 2, None, None)
            return ready.wait(timeout)

        def tell(line):
            if line.startswith("SPEAK"):
                callback(speech + tail, (len(speech) + len(tail)) // 2, None, None)

        factory = Mock(side_effect=[first, SimpleNamespace(set=ready.set, wait=lead_wait), finished])
        with patch.object(microphone_capture, "threading", SimpleNamespace(Event=factory)), \
             patch.dict(sys.modules, msvcrt=SimpleNamespace(kbhit=Mock(side_effect=AssertionError("console input")))):
            pcm, _ = comparison.capture_with_ready(0, SimpleNamespace(RawInputStream=stream), "", tell=tell, automatic=True)
        self.assertEqual(pcm, b"\0\0" + lead + speech + tail)

    def test_capture_waits_for_valid_pcm_and_preserves_the_lead_and_speech(self):
        events = []
        first = threading.Event()
        ready = threading.Event()
        lead = struct.pack("<h", 7) * comparison.LEAD_FRAMES
        speech = struct.pack("<hh", -2000, 2000) * 1600
        callback = None

        def stream(**options):
            nonlocal callback
            callback = options["callback"]

            class Stream:
                def __enter__(self):
                    events.append("started")
                    callback(b"\0\0", 1, None, None)
                    return self

                def __exit__(self, *_args):
                    events.append("closed")

            return Stream()

        def deliver_lead(timeout):
            self.assertEqual(events, ["started", "READY"])
            callback(lead[:-2], comparison.LEAD_FRAMES - 1, None, None)
            self.assertFalse(ready.is_set())
            callback(lead[-2:], 1, None, None)
            return ready.wait(timeout)

        def cue(line):
            cue_type = line.split()[0].rstrip(".:")
            events.append(cue_type)
            if cue_type == "SPEAK":
                callback(speech, len(speech) // 2, None, None)

        audio = SimpleNamespace(RawInputStream=stream)
        keyboard = SimpleNamespace(kbhit=lambda: True, getwch=lambda: "\r")
        pre_speech = SimpleNamespace(set=ready.set, wait=deliver_lead)
        event_factory = Mock(side_effect=[first, pre_speech, threading.Event()])
        with patch.dict(sys.modules, sounddevice=audio, msvcrt=keyboard), \
                patch.object(microphone_capture, "threading", SimpleNamespace(Event=event_factory)):
            pcm, timing = comparison.capture_with_ready(0, audio, "Test sentence.", tell=cue)

        self.assertEqual(events, ["started", "READY", "SPEAK", "closed"])
        self.assertEqual(timing["frames_at_speak"], comparison.LEAD_FRAMES + 1)
        self.assertEqual(pcm, b"\0\0" + lead + speech)
        self.assertIs(audio.RawInputStream, stream)
        lines = []
        comparison.print_measurements(pcm, timing, tell=lines.append)
        self.assertIn("peak 2000 counts (-24.29 dBFS)", lines[0])
        self.assertEqual(lines[1], "Detected speech 1.240 to 1.450 s | speech RMS -24.50 dBFS")
        self.assertIn("Audio buffered at SPEAK 1.250 s", lines[3])

    def test_overflow_before_first_block_reports_failure_without_speak_cue(self):
        class CallbackAbort(Exception):
            pass

        def stream(**options):
            class Stream:
                def __enter__(self):
                    with self_test.assertRaises(CallbackAbort):
                        options["callback"](b"\0\0", 1, None, "input overflow")
                    return self

                def __exit__(self, *_args):
                    pass

            return Stream()

        self_test = self
        audio = SimpleNamespace(RawInputStream=stream, CallbackAbort=CallbackAbort)
        lines = []
        with patch.dict(sys.modules, sounddevice=audio), \
                self.assertRaisesRegex(ValueError, "input overflow"):
            comparison.capture_with_ready(0, audio, "Test sentence.", tell=lines.append)
        self.assertEqual(lines, [])
        self.assertIs(audio.RawInputStream, stream)

    def test_live_clip_requires_enter_and_escape_closes_without_a_clip(self):
        for escape, failure in ((False, ValueError), (True, InterruptedError)):
            with self.subTest(escape=escape):
                events = []
                first, ready, finished = (threading.Event() for _ in range(3))

                def stream(**options):
                    class Stream:
                        def __enter__(self):
                            options["callback"](b"\0\0", 1, None, None)
                            return self

                        def __exit__(self, *_args):
                            events.append("closed")

                    def deliver_lead(timeout):
                        options["callback"](b"\0\0" * comparison.LEAD_FRAMES, comparison.LEAD_FRAMES, None, None)
                        return ready.wait(timeout)

                    lead.wait = deliver_lead
                    return Stream()

                def tell(line):
                    if line.startswith("SPEAK") and not escape:
                        finished.set()

                lead = SimpleNamespace(set=ready.set)
                audio = SimpleNamespace(RawInputStream=stream)
                keyboard = SimpleNamespace(kbhit=lambda: True, getwch=lambda: "\x1b")
                factory = Mock(side_effect=[first, lead, finished])
                with patch.dict(sys.modules, msvcrt=keyboard), \
                        patch.object(microphone_capture, "threading", SimpleNamespace(Event=factory)), self.assertRaises(failure):
                    comparison.capture_with_ready(0, audio, "", tell=tell, require_enter=True)
                self.assertEqual(events, ["closed"])

    def test_comparison_saves_and_plays_back_both_unmodified_takes(self):
        devices = [{"name": name, "hostapi": 0, "max_input_channels": 1} for name in ("Realtek", "pTron")]
        audio = SimpleNamespace(query_devices=lambda: devices, query_hostapis=lambda _: {"name": "MME"},
                                check_input_settings=Mock(), PortAudioError=OSError)
        playback = SimpleNamespace(PlaySound=Mock(), SND_MEMORY=4, SND_NODEFAULT=2)
        captures = [struct.pack("<hhh", 0, 100, 0), struct.pack("<hhh", 0, 200, 0)]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory), \
                patch.dict(sys.modules, sounddevice=audio, winsound=playback), \
                patch("builtins.input", side_effect=["0", "1"]), patch("builtins.print"), \
                patch.object(comparison, "exclusive_smoke", return_value=nullcontext()), \
                patch.object(comparison, "capture_with_ready", side_effect=[(pcm, {}) for pcm in captures]) as capture, \
                patch.object(comparison, "print_measurements"):
            self.assertEqual(comparison.main(), 0)
            results = Path(directory) / "JarvisMK37" / "MicrophoneComparison"
            self.assertEqual([call.args[0] for call in capture.call_args_list], [0, 1])
            self.assertEqual(len({call.args[2] for call in capture.call_args_list}), 1)
            for event, name, expected in zip(playback.PlaySound.call_args_list, ("realtek.wav", "ptron.wav"), captures):
                (path,) = results.glob(f"*/{name}")
                wav = path.read_bytes()
                self.assertEqual(event.args, (wav, 6))
                with wave.open(io.BytesIO(wav), "rb") as reader:
                    self.assertEqual((reader.getframerate(), reader.getnchannels(), reader.getsampwidth()),
                                     (16000, 1, 2))
                    self.assertEqual(reader.readframes(reader.getnframes()), expected)
