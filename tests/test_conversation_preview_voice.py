"""Push-to-talk integration tests using synthetic capture and fake provider I/O."""

from contextlib import redirect_stderr, redirect_stdout
import io
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import httpx

from benchmarks import conversation_preview_io as audio, voice_approval_preview as app
from benchmarks.conversation_preview_live import configured_groq_microphone_speech
from core import groq_stt, providers


PCM = b"\x00\x00" * 3200 + b"\x80\x08\x80\xf7" * 1600


class PushToTalkTests(unittest.TestCase):
    def test_two_microphone_turns_close_before_transcription_and_playback(self):
        order = []
        mic_open = False

        def capture(_cancel):
            nonlocal mic_open
            self.assertFalse(mic_open)
            mic_open = True
            try:
                order.append("capture")
                return audio.SpeechTurn(PCM)
            finally:
                mic_open = False
                order.append("close")

        def check_phase(phase, result):
            def adapter(*args):
                self.assertFalse(mic_open)
                order.append(phase)
                if phase == "play":
                    args[2]()
                return result
            return adapter

        inputs = iter(("", "/talk", "q"))
        app.preview(read=lambda _: next(inputs), tell=lambda _: None, conversation=True, capture=capture,
                    microphone_speech=check_phase("stt", audio.SpeechResult("Explain tracebacks", "ok")),
                    reply=check_phase("reply", "Inspect the final line."), tts=check_phase("play", None))
        self.assertEqual(order, ["capture", "close", "stt", "reply", "play"] * 2)

    def test_pending_approval_and_wav_input_cannot_use_cloud_microphone_port(self):
        capture = Mock(return_value=audio.SpeechTurn(PCM))
        cloud = Mock()
        lines = []
        inputs = iter((audio.SpeechTurn(PCM), "set volume to 30", "", "show me", "no", "q"))
        self.assertEqual(app.preview(read=lambda _: next(inputs), tell=lines.append, conversation=True,
                                     capture=capture, microphone_speech=cloud), "DENIED")
        capture.assert_not_called()
        cloud.assert_not_called()
        self.assertTrue(any("Approval stays local" in line for line in lines))

    def test_capture_and_provider_failures_return_to_typing(self):
        lines = []
        capture = Mock(side_effect=[InterruptedError, audio.SpeechUnavailable("Microphone is busy."), audio.SpeechTurn(PCM)])
        cloud = Mock(side_effect=audio.SpeechUnavailable("Groq transcription returned HTTP 429"))
        turns = iter(("", "", "", "hello", "q"))
        reply = Mock(return_value="Typed reply recovered.")
        app.preview(read=lambda _: next(turns), tell=lines.append, conversation=True, capture=capture,
                    microphone_speech=cloud, reply=reply)
        cloud.assert_called_once()
        reply.assert_called_once()
        self.assertTrue(any("Turn cancelled" in line for line in lines))
        self.assertTrue(any("Microphone is busy" in line for line in lines))
        self.assertTrue(any("HTTP 429" in line for line in lines))
        self.assertIn("Typed reply recovered.", lines)

    def test_cli_text_permission_does_not_enable_cloud_audio(self):
        with patch.object(app, "configured_groq_reply", return_value=("configured", Mock())), \
                patch.object(app, "configured_groq_microphone_speech") as cloud, patch.object(app, "preview") as preview, \
                redirect_stdout(io.StringIO()):
            app.main(["--conversation", "--allow-groq-text", "--push-to-talk"])
            cloud.assert_not_called()
            self.assertIsNone(preview.call_args.kwargs["microphone_speech"])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                app.main(["--conversation", "--allow-groq-audio"])
            cloud.assert_not_called()

    def test_cli_audio_permission_binds_only_microphone_recognition(self):
        cloud = Mock()
        output = io.StringIO()
        with patch.object(app, "configured_groq_reply") as text, \
                patch.object(app, "configured_groq_microphone_speech", return_value=("configured-stt", cloud)), \
                patch.object(app, "preview") as preview, redirect_stdout(output):
            self.assertEqual(app.main(["--conversation", "--push-to-talk", "--allow-groq-audio"]), 0)
        text.assert_not_called()
        self.assertIs(preview.call_args.kwargs["microphone_speech"], cloud)
        self.assertIsNone(preview.call_args.kwargs["speech"])
        self.assertIn("configured-stt", output.getvalue())

    def test_command_audio_selects_microphone_and_checks_for_speech_after_cue(self):
        class PortAudioError(Exception):
            pass

        device = SimpleNamespace(query_devices=Mock(return_value={"name": "Realtek microphone"}),
                                 check_input_settings=Mock(), PortAudioError=PortAudioError)
        cancel = Event()
        with patch.dict(sys.modules, sounddevice=device), \
                patch("core.speech_input.capture_with_ready",
                      side_effect=[(PCM, {"frames_at_speak": 3200}), (bytes(len(PCM)), {"frames_at_speak": 3200})]) as capture:
            self.assertEqual(audio.record_microphone(cancel, device=2).pcm, PCM)
            with self.assertRaisesRegex(audio.SpeechUnavailable, "No speech detected"):
                audio.record_microphone(cancel, device=2)
        device.check_input_settings.assert_called_with(device=2, samplerate=16000, channels=1, dtype="int16")
        self.assertTrue(capture.call_args.kwargs["require_enter"])


class PreviewCloudSpeechTests(unittest.TestCase):
    def test_session_consent_sends_only_bounded_audio_via_existing_adapter(self):
        response = Mock()
        response.json.return_value = {"text": "recognized speech"}
        local = Mock(side_effect=[audio.SpeechResult("local result", "ok"), audio.SpeechResult()])
        with patch.object(providers, "_load_settings", return_value={}), \
                patch.object(providers, "_get_groq_key", return_value="synthetic"), \
                patch("httpx.post", return_value=response) as post:
            model, speech = configured_groq_microphone_speech(local)
            self.assertEqual(model, "whisper-large-v3-turbo")
            self.assertEqual(speech(audio.SpeechTurn(PCM), Event()).text, "local result")
            post.assert_not_called()
            self.assertEqual(speech(audio.SpeechTurn(PCM), Event()).text, "recognized speech")
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], groq_stt.GROQ_TRANSCRIPTIONS_URL)
        self.assertEqual(post.call_args.kwargs["data"]["model"], model)
        _, content, content_type = post.call_args.kwargs["files"]["file"]
        self.assertEqual(content_type, "audio/wav")
        with wave.open(io.BytesIO(content), "rb") as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
            self.assertEqual(wav.readframes(wav.getnframes()), PCM)

    def test_model_drift_and_cancellation_prevent_upload(self):
        with patch.object(providers, "_load_settings", return_value={}) as settings, \
                patch.object(providers, "_get_groq_key", return_value="synthetic"), patch.object(httpx, "post") as post:
            _, speech = configured_groq_microphone_speech()
            cancel = Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                speech(audio.SpeechTurn(PCM), cancel)
            cancel.clear()
            settings.return_value = {"groq_stt_model": "different-model"}
            with self.assertRaisesRegex(audio.SpeechUnavailable, "model changed"):
                speech(audio.SpeechTurn(PCM), cancel)
            post.assert_not_called()
