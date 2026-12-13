from __future__ import annotations

import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from core import groq_stt, stt


class GroqSTTAdapterTests(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "groq_stt_enabled": True,
            "groq_stt_model": "whisper-large-v3-turbo",
            "groq_stt_timeout_seconds": 12,
        }

    def test_cloud_stt_is_disabled_by_default_and_does_not_read_credentials(self):
        with patch("core.providers._load_settings", return_value={}), \
             patch("core.providers._get_groq_key") as get_key, \
             patch("httpx.post") as post:
            with self.assertRaisesRegex(groq_stt.GroqSTTError, "disabled"):
                groq_stt.transcribe_command_pcm(b"\0\0" * 1600)
        get_key.assert_not_called()
        post.assert_not_called()

    def test_missing_api_credentials_prevent_upload(self):
        with patch("core.providers._load_settings", return_value=self.settings), \
             patch("core.providers._get_groq_key", return_value=""), \
             patch("httpx.post") as post:
            with self.assertRaisesRegex(groq_stt.GroqSTTError, "credentials"):
                groq_stt.transcribe_command_pcm(b"\0\0" * 1600)
        post.assert_not_called()

    def test_multipart_request_uses_configured_model_and_bounded_timeout(self):
        response = SimpleNamespace(
            raise_for_status=Mock(), json=lambda: {"text": "  open calculator  "},
        )
        with patch("core.providers._load_settings", return_value=self.settings), \
             patch("core.providers._get_groq_key", return_value="test-secret"), \
             patch("httpx.post", return_value=response) as post:
            result = groq_stt.transcribe_command_pcm(b"\0\0" * 1600)

        self.assertEqual((result.text, result.provider, result.model),
                         ("open calculator", "groq", "whisper-large-v3-turbo"))
        args, kwargs = post.call_args
        self.assertEqual(args[0], groq_stt.GROQ_TRANSCRIPTIONS_URL)
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer test-secret"})
        self.assertEqual(kwargs["data"], {
            "model": "whisper-large-v3-turbo", "response_format": "json", "language": "en",
        })
        self.assertEqual(kwargs["files"]["file"][0], "command.wav")
        self.assertEqual(kwargs["files"]["file"][2], "audio/wav")
        self.assertLessEqual(kwargs["timeout"].read, 60)
        # The audio bytes are held by the adapter; they are never included in logs.
        self.assertNotIn("test-secret", repr(kwargs["files"]))

    def test_timeout_and_http_errors_are_sanitized(self):
        with patch("core.providers._load_settings", return_value=self.settings), \
             patch("core.providers._get_groq_key", return_value="test-secret"), \
             patch("httpx.post", side_effect=httpx.ReadTimeout("private details")):
            with self.assertRaisesRegex(groq_stt.GroqSTTError, "timed out") as caught:
                groq_stt.transcribe_command_pcm(b"\0\0" * 1600)
        self.assertNotIn("private details", str(caught.exception))

        response = Mock()
        response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "private response details", request=Mock(), response=SimpleNamespace(status_code=503),
        )
        with patch("core.providers._load_settings", return_value=self.settings), \
             patch("core.providers._get_groq_key", return_value="test-secret"), \
             patch("httpx.post", return_value=response):
            with self.assertRaisesRegex(groq_stt.GroqSTTError, "HTTP 503") as caught:
                groq_stt.transcribe_command_pcm(b"\0\0" * 1600)
        self.assertNotIn("private response details", str(caught.exception))

    def test_malformed_response_and_oversized_audio_are_rejected(self):
        with patch("core.providers._load_settings", return_value=self.settings), \
             patch("core.providers._get_groq_key", return_value="test-secret"), \
             patch("httpx.post", return_value=SimpleNamespace(
                 raise_for_status=Mock(), json=lambda: {"text": 42},
             )):
            with self.assertRaisesRegex(groq_stt.GroqSTTError, "malformed"):
                groq_stt.transcribe_command_pcm(b"\0\0" * 1600)

        with patch("core.providers._load_settings", return_value=self.settings), \
             patch("httpx.post") as post:
            with self.assertRaisesRegex(groq_stt.GroqSTTError, "30 second"):
                groq_stt.transcribe_command_pcm(b"\0" * (groq_stt.MAX_PCM_BYTES + 1))
        post.assert_not_called()

    def test_adapter_does_not_open_a_microphone_or_upload_unsolicited_audio(self):
        sounddevice = ModuleType("sounddevice")
        sounddevice.InputStream = Mock()
        with patch.dict(sys.modules, {"sounddevice": sounddevice}), \
             patch("core.providers._load_settings", return_value=self.settings), \
             patch("core.providers._get_groq_key", return_value="test-secret"), \
             patch("httpx.post", return_value=SimpleNamespace(
                 raise_for_status=Mock(), json=lambda: {"text": "ok"},
             )):
            groq_stt.transcribe_command_pcm(b"\0\0" * 1600)
        sounddevice.InputStream.assert_not_called()

    def test_stt_upload_requires_explicit_command_audio_flag(self):
        stt._set_stt_status(stt.STTState.UNAVAILABLE, provider="local", reason="no profile")
        with patch("core.stt._run_admitted_local_model", return_value=(False, None, "admission")), \
             patch("core.stt._fallback_after_primary_failure", return_value=""), \
             patch("core.stt._transcribe_cloud_command") as cloud:
            self.assertEqual(stt.transcribe_pcm(b"\0\0" * 1600), "")
        cloud.assert_not_called()

    def test_stt_routes_denied_local_request_to_explicit_cloud_command_route(self):
        stt._set_stt_status(stt.STTState.UNAVAILABLE, provider="local", reason="no profile")
        with patch("core.stt._run_admitted_local_model", return_value=(False, None, "admission")), \
             patch("core.stt._fallback_after_primary_failure", return_value=""), \
             patch("core.stt._transcribe_cloud_command", return_value="open calculator") as cloud:
            text = stt.transcribe_pcm(b"\0\0" * 1600, allow_cloud=True)
        self.assertEqual(text, "open calculator")
        cloud.assert_called_once()

    def test_admitted_local_transcription_takes_priority_over_cloud(self):
        with patch("core.stt._run_admitted_local_model",
                   return_value=(True, "local transcript", "success")), \
             patch("core.stt._transcribe_cloud_command") as cloud:
            text = stt.transcribe_pcm(b"\0\0" * 1600, allow_cloud=True)
        self.assertEqual(text, "local transcript")
        cloud.assert_not_called()


if __name__ == "__main__":
    unittest.main()
