"""Verify the opt-in live wiring without sending text or playing audio."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import httpx

from benchmarks.conversation_preview_io import SpeechResult, SpeechTurn
from core import conversation_ports as live
from core.conversation_ports import (ReplyUnavailable, SpeechOutputError, configured_groq_reply,
                                                  play_isabella, play_windows_runtime, preferred_tts)
from benchmarks.voice_approval_preview import preview
from core import providers, tts
from core.resource_manager import (KOKORO_CHARACTERIZATION_MODEL, MemoryPressure, ModelResourceProfile,
                                   ResourceManager, ResourceSnapshot)


def turn(text, role="user"):
    return {"role": role, "parts": [{"text": text}]}


class LiveReplyTests(unittest.TestCase):
    def setUp(self):
        settings = patch.object(providers, "_load_settings", return_value={"llm_provider": "groq", "llm_model": "configured"})
        credential = patch.object(providers, "_get_groq_key", return_value="synthetic")
        settings.start()
        self.key = credential.start()
        self.addCleanup(settings.stop)
        self.addCleanup(credential.stop)

    def test_uses_configured_groq_text_path_and_bounded_history(self):
        model, reply = configured_groq_reply()
        self.assertEqual(model, "configured")
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": "answer"}}]}
        with patch.object(httpx, "post", return_value=response) as post, patch.object(providers, "llm_generate") as fallback:
            self.assertEqual(reply([turn(str(i)) for i in range(8)] + [turn("x" * 2120)], Event()), "answer")
            fallback.assert_not_called()
        payload = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["timeout"], 15)
        self.assertEqual(payload["model"], "configured")
        self.assertNotIn("tools", payload)
        context = json.loads(payload["messages"][1]["content"])
        self.assertEqual(len(context), 7)
        self.assertEqual(context[0]["text"], "2")
        self.assertEqual(len(context[-1]["text"]), 2000)

    def test_missing_key_and_provider_failures_are_sanitized(self):
        self.key.return_value = ""
        with self.assertRaisesRegex(ReplyUnavailable, "GROQ_API_KEY"):
            configured_groq_reply()
        self.key.return_value = "synthetic"
        _, reply = configured_groq_reply()
        request = httpx.Request("POST", "https://example.test")
        errors = [(httpx.ReadTimeout("secret response"), "timed out")]
        for code, message in ((401, "credential"), (429, "rate-limiting"), (503, "unavailable")):
            error = httpx.HTTPStatusError("secret response", request=request, response=httpx.Response(code))
            errors.append((error, message))
        for failure, expected in errors:
            with self.subTest(failure=failure), patch.object(providers, "_groq_generate", side_effect=failure) as call:
                with self.assertRaisesRegex(ReplyUnavailable, expected) as caught:
                    reply([turn("question")], Event())
                self.assertNotIn("secret response", str(caught.exception))
                call.assert_called_once()

    def test_cancellation_discards_late_reply_and_avoids_a_new_request(self):
        _, reply = configured_groq_reply()
        cancel = Event()

        def late(*_args, **_kwargs):
            cancel.set()
            return "late response"

        with patch.object(providers, "_groq_generate", side_effect=late) as generate:
            with self.assertRaises(InterruptedError):
                reply([turn("first")], cancel)
            with self.assertRaises(InterruptedError):
                reply([turn("second")], cancel)
            generate.assert_called_once()

    def test_preview_keeps_approval_turns_local_and_followup_history_intact(self):
        _, reply = configured_groq_reply()
        audio = SpeechTurn(b"\0\0")
        inputs = iter(("hello", "set volume to 30", "yes", "maybe later", "show me", "no", audio, "q"))
        speech = Mock(return_value=SpeechResult("what did I just say?", "ok"))
        lines = []
        with patch.object(providers, "_groq_generate", side_effect=("yes, proceed", "You greeted me.")) as generate:
            self.assertEqual(preview(read=lambda _: next(inputs), tell=lines.append, conversation=True,
                                     reply=reply, speech=speech), "DENIED")
        self.assertEqual(generate.call_count, 2)
        history = json.loads(generate.call_args.args[0])
        self.assertEqual(history, [{"role": "user", "text": "hello"},
                                   {"role": "assistant", "text": "yes, proceed"},
                                   {"role": "user", "text": "what did I just say?"}])
        self.assertEqual(sum("still pending" in line for line in lines), 2)
        self.assertTrue(any("read-only details" in line for line in lines))


class LiveTtsTests(unittest.TestCase):
    def setUp(self):
        # These tests inject the legacy synthesizer and test shared playback.
        availability = patch("core.windows_speech.available", return_value=False)
        availability.start()
        self.addCleanup(availability.stop)

    def test_existing_kokoro_route_keeps_the_configured_voice(self):
        pipeline = object()
        def write_fixture(_pipeline, _text, output_path, **_kwargs):
            Path(output_path).write_bytes(b"mock audio")
            return True

        with TemporaryDirectory() as directory, patch.object(tts, "_get_kokoro_pipeline", return_value=pipeline), \
                patch.object(tts, "_get_settings", return_value={"kokoro_voice": "af_heart"}), \
                patch.object(tts, "_write_kokoro_wav", side_effect=write_fixture) as write:
            path = str(Path(directory) / "reply.wav")
            self.assertEqual(tts._kokoro_generate("reply", path), path)
        write.assert_called_once_with(pipeline, "reply", path, voice="af_heart", language="en-us")

    def test_uncharacterized_isabella_uses_windows_without_initializing_kokoro(self):
        manager = ResourceManager()
        report = []
        speak = preferred_tts(tell=report.append)
        cancel, started = Event(), Mock()
        with patch("core.resource_manager.get_resource_manager", return_value=manager), \
                patch.object(tts, "_create_kokoro_pipeline") as load, \
                patch.object(live, "play_windows_runtime") as windows:
            speak("reply", cancel, started)
        load.assert_not_called()
        windows.assert_called_once_with("reply", cancel, started)
        self.assertEqual(report, ["Speech output via Windows WinRT TTS."])
        self.assertEqual(manager.active_lease_count, 0)

    def test_desktop_fallback_selects_female_voice_and_reports_isabella_denial_once(self):
        manager = ResourceManager()
        report = []
        speak = preferred_tts(tell=report.append, female_only=True)
        with patch("core.resource_manager.get_resource_manager", return_value=manager), \
             patch.object(tts, "_create_kokoro_pipeline") as load, \
             patch.object(live, "play_windows_runtime") as windows:
            speak("first reply", Event(), Mock())
            speak("second reply", Event(), Mock())
        load.assert_not_called()
        self.assertEqual(windows.call_count, 2)
        self.assertTrue(all(call.kwargs == {"female_only": True} for call in windows.call_args_list))
        self.assertEqual(len(report), 2)
        self.assertIn("uncharacterized", report[0])
        self.assertIn("female voice", report[1])

    def test_admitted_isabella_synthesizes_under_lease_and_cleans_file(self):
        manager = ResourceManager()
        manager.register_model_profile(ModelResourceProfile("tts", KOKORO_CHARACTERIZATION_MODEL, 1024, 1024, "fixture"))
        manager.sample = lambda: ResourceSnapshot(4096, .5, 0, MemoryPressure.NORMAL, 1000, 100_000, 99_000)
        pipeline = object()
        paths = []

        def generate(model, text, target, *, voice, language):
            self.assertIs(model, pipeline)
            self.assertEqual((text, voice, language), ("reply", "bf_isabella", "en-gb"))
            self.assertEqual(manager.active_lease_count, 1)
            Path(target).write_bytes(b"mock audio")
            return True

        def play(target, _cancel, started):
            self.assertEqual(manager.active_lease_count, 0)
            self.assertEqual(Path(target).read_bytes(), b"mock audio")
            paths.append(Path(target))
            started()

        with patch.object(live, "_play_wav", side_effect=play) as output, \
                patch("core.resource_manager.get_resource_manager", return_value=manager), \
                patch.object(tts, "_create_kokoro_pipeline", return_value=pipeline), \
                patch.object(tts, "_write_kokoro_wav", side_effect=generate):
            self.assertTrue(play_isabella("reply", Event(), Mock()))
        output.assert_called_once()
        self.assertFalse(paths[0].exists())
        self.assertEqual(manager.active_lease_count, 0)

    def test_failed_synthesis_releases_admission_before_fallback(self):
        manager = ResourceManager()
        manager.register_model_profile(ModelResourceProfile("tts", KOKORO_CHARACTERIZATION_MODEL, 1024, 1024, "fixture"))
        manager.sample = lambda: ResourceSnapshot(4096, .5, 0, MemoryPressure.NORMAL, 1000, 100_000, 99_000)
        report = []
        with patch("core.resource_manager.get_resource_manager", return_value=manager), \
                patch.object(tts, "_create_kokoro_pipeline", side_effect=RuntimeError("controlled")), \
                patch.object(live, "play_windows_runtime") as fallback:
            speak = preferred_tts(tell=report.append)
            speak("reply", Event(), Mock())
        fallback.assert_called_once()
        self.assertIn("Isabella synthesis was unavailable. Using Windows speech.", report)
        self.assertEqual(manager.active_lease_count, 0)

    def test_cancelled_winrt_synthesis_skips_playback_and_cleans_file(self):
        cancel = Event()
        paths = []

        def write(_text, path):
            path.write_bytes(b"mock audio")
            paths.append(path)
            cancel.set()

        with patch("core.conversation_ports.write_windows_speech", side_effect=write), \
                patch("core.conversation_ports._play_wav") as play, self.assertRaises(InterruptedError):
            play_windows_runtime("reply", cancel, Mock())
        play.assert_not_called()
        self.assertFalse(paths[0].exists())

    def test_five_consecutive_replies_preserve_samples_and_wait_for_drain(self):
        rate = 16000
        words = b"\x01\x00" + b"\x02\x00" * 200 + b"\x03\x00"
        expected = (bytes(round(rate * live.OUTPUT_LEAD_S) * 2) + words
                    + bytes(round(rate * live.OUTPUT_TAIL_S) * 2))
        paths, streams = [], []

        def synthesize(_text, path):
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(words)
            paths.append(path)

        class DeferredDrain(Event):
            def wait(_event, timeout=None):
                self.assertTrue(paths[-1].is_file())
                streams[-1].finish()
                return super().wait(timeout)

        def make_stream(**kwargs):
            stream = FakeOutputStream(**kwargs)
            streams.append(stream)
            return stream

        with patch.dict(sys.modules, sounddevice=fake_sounddevice(make_stream)), \
                patch.object(live, "Event", DeferredDrain), patch.object(live, "write_windows_speech", side_effect=synthesize):
            say = preferred_tts(tell=lambda _: None, windows_only=True)
            for i in range(5):
                started = Mock(side_effect=lambda: self.assertTrue(paths[-1].is_file()))
                say(f"Reply {i}", Event(), started)
                started.assert_called_once()
        self.assertEqual(len(streams), 5)
        for stream, path in zip(streams, paths):
            self.assertEqual(stream.pcm[:len(expected)], expected)
            self.assertTrue(stream.closed and stream.drained)
            self.assertFalse(stream.aborted or path.exists())

    def test_cancellation_aborts_playback_and_closes_stream(self):
        cancel = Event()
        stream = None

        def make_stream(**kwargs):
            nonlocal stream
            stream = FakeOutputStream(**kwargs)
            return stream

        with TemporaryDirectory() as directory, patch.dict(sys.modules, sounddevice=fake_sounddevice(make_stream)):
            path = Path(directory) / "reply.wav"
            write_test_wav(path)
            with self.assertRaises(InterruptedError):
                live._play_wav(path, cancel, cancel.set)
        self.assertTrue(stream.aborted and stream.closed)
        self.assertFalse(stream.drained)

    def test_unexpected_early_drain_is_visible_and_next_turn_can_retry(self):
        streams = []

        def make_stream(**kwargs):
            stream = FakeOutputStream(**kwargs)
            if not streams:
                stream.start = stream.finish
            else:
                start = stream.start

                def start_and_drain():
                    start()
                    stream.finish()

                stream.start = start_and_drain
            streams.append(stream)
            return stream

        inputs = iter(("first question", "second question", "q"))
        lines = []
        with patch.dict(sys.modules, sounddevice=fake_sounddevice(make_stream)), \
                patch.object(live, "write_windows_speech", side_effect=lambda _, path: write_test_wav(path)):
            preview(read=lambda _: next(inputs), tell=lines.append, conversation=True,
                    reply=Mock(side_effect=("first answer", "second answer")), tts=preferred_tts(tell=lines.append, windows_only=True))
        self.assertTrue(any("stopped before the full reply" in line for line in lines))
        self.assertIn("second answer", lines)
        self.assertEqual(lines.count("[SPEAKING]"), 2)
        self.assertTrue(streams[0].aborted and streams[0].closed)
        self.assertTrue(streams[1].drained and streams[1].closed)

    def test_missing_completion_signal_times_out_and_closes_stream(self):
        stream = Mock(latency=.02)
        audio = fake_sounddevice(Mock(return_value=stream))
        with TemporaryDirectory() as directory, patch.dict(sys.modules, sounddevice=audio), \
                patch.object(live.time, "monotonic", side_effect=(0, 10)):
            path = Path(directory) / "reply.wav"
            write_test_wav(path)
            with self.assertRaisesRegex(SpeechOutputError, "playback deadline"):
                live._play_wav(path, Event(), Mock())
        stream.abort.assert_called_once()
        stream.close.assert_called_once_with(ignore_errors=False)


class CallbackStop(Exception):
    pass


class PortAudioError(Exception):
    pass


class FakeOutputStream:
    latency = .02

    def __init__(self, *, callback, finished_callback, **_settings):
        self.callback, self.finished_callback = callback, finished_callback
        self.pcm = bytearray()
        self.closed = self.drained = self.aborted = False

    def start(self):
        for _ in range(100):
            chunk = bytearray(640)
            try:
                self.callback(chunk, 320, None, None)
            except CallbackStop:
                self.pcm.extend(chunk)
                return
            self.pcm.extend(chunk)
        raise AssertionError("Playback did not reach the last test buffer.")

    def finish(self):
        self.drained = True
        self.finished_callback()

    def close(self, **_kwargs):
        self.closed = True

    def abort(self):
        self.aborted = True


def fake_sounddevice(factory):
    return SimpleNamespace(RawOutputStream=factory, CallbackStop=CallbackStop,
                           CallbackAbort=RuntimeError, PortAudioError=PortAudioError)


def write_test_wav(path):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x01\x00" * 50)
