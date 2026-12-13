"""Opt-in Groq speech transcription for one bounded, completed command clip."""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass

GROQ_TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_MODEL = "whisper-large-v3-turbo"
SAMPLE_RATE = 16_000
MAX_COMMAND_SECONDS = 30
MAX_PCM_BYTES = SAMPLE_RATE * 2 * MAX_COMMAND_SECONDS


class GroqSTTError(RuntimeError):
    """Sanitized, content-free cloud transcription failure."""


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    provider: str
    model: str


def configured_model(settings) -> str:
    return str(settings.get("groq_stt_model") or DEFAULT_MODEL).strip()


def transcribe_command_pcm(pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE, *,
                           authorized_preview_model: str | None = None, cancel_event=None) -> TranscriptionResult:
    """Upload one completed command under settings or explicit session consent for its model."""
    from core.providers import _get_groq_key, _load_settings

    settings = _load_settings()
    if settings.get("groq_stt_enabled") is not True and authorized_preview_model is None:
        raise GroqSTTError("cloud STT is disabled in configuration")
    if not isinstance(pcm_bytes, bytes) or not pcm_bytes:
        raise GroqSTTError("command audio is empty")
    if sample_rate != SAMPLE_RATE:
        raise GroqSTTError("cloud STT accepts command audio at 16 kHz only")
    if len(pcm_bytes) > MAX_PCM_BYTES:
        raise GroqSTTError("command audio exceeds the 30 second buffer limit")

    api_key = _get_groq_key()
    if not api_key:
        raise GroqSTTError("Groq credentials are not configured")

    model = configured_model(settings)
    if not model:
        raise GroqSTTError("Groq STT model is not configured")
    if authorized_preview_model is not None and model != authorized_preview_model:
        raise GroqSTTError("Groq STT model changed. Restart the preview to authorize it.")
    try:
        timeout_seconds = float(settings.get("groq_stt_timeout_seconds", 30))
    except (TypeError, ValueError):
        timeout_seconds = 30.0
    timeout_seconds = min(max(timeout_seconds, 1.0), 60.0)

    audio_file = io.BytesIO()
    with wave.open(audio_file, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm_bytes)
    audio_bytes = audio_file.getvalue()

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Transcription cancelled before upload.")
    import httpx

    try:
        response = httpx.post(
            GROQ_TRANSCRIPTIONS_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            data={"model": model, "response_format": "json", "language": "en"},
            files={"file": ("command.wav", audio_bytes, "audio/wav")},
            timeout=httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds)),
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException as exc:
        raise GroqSTTError("Groq transcription timed out") from exc
    except httpx.HTTPStatusError as exc:
        raise GroqSTTError(f"Groq transcription returned HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise GroqSTTError("Groq transcription request failed") from exc
    except (ValueError, TypeError) as exc:
        raise GroqSTTError("Groq returned malformed transcription data") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
        raise GroqSTTError("Groq returned malformed transcription data")
    return TranscriptionResult(payload["text"].strip(), "groq", model)
