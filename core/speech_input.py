"""Bounded command-audio capture and speech provider adapters."""

from dataclasses import dataclass
from threading import Event
from typing import Protocol

from core.microphone_capture import PCM_LIMIT, RATE, capture_with_ready

MAX_PCM_BYTES = PCM_LIMIT


@dataclass(frozen=True)
class SpeechTurn:
    pcm: bytes

    def __post_init__(self):
        if type(self.pcm) is not bytes or not 0 < len(self.pcm) <= MAX_PCM_BYTES or len(self.pcm) % 2:
            raise ValueError("Expected up to 12 seconds of complete PCM16 samples.")


@dataclass(frozen=True)
class SpeechResult:
    text: str = ""
    status: str = "unavailable"
    provider: str = ""
    detail: str = ""


class SpeechProvider(Protocol):
    """Local and future cloud adapters share this completed-command interface."""

    def __call__(self, turn: SpeechTurn, cancel: Event) -> SpeechResult: ...


class SpeechUnavailable(RuntimeError):
    """A user-facing capture or transcription failure."""


class NoSpeechDetected(SpeechUnavailable):
    """Capture opened successfully but did not contain a usable command."""


def command_speech_bounds(pcm, cue_frame):
    """Detect sustained speech relative to the microphone's READY noise floor."""
    from core.native_speech_vad import NativeVADUnavailable, speech_bounds

    try:
        return speech_bounds(pcm, cue_frame)
    except NativeVADUnavailable:
        pass  # Preserve the existing implementation if the optional library is unavailable.
    import numpy as np

    width = RATE // 50
    samples = np.frombuffer(pcm, dtype="<i2")
    count = len(samples) // width
    if count < 4:
        return None
    blocks = samples[:count * width].reshape(-1, width)
    levels = blocks.std(axis=1)
    baseline = levels[:max(1, min(cue_frame // width - 5, 28))]
    floor, upper = np.percentile(baseline, [25, 80])
    limit = max(32, floor * 1.32, floor + 3 * (upper - floor) + 12)
    # Preserve speech that started just before the visual cue.
    search = max(0, cue_frame // width - 15)
    active = levels[search:] >= limit
    if len(active) < 3:
        return None
    sustained = np.flatnonzero(active[:-2] & active[1:-1] & active[2:])
    if not len(sustained):
        return None
    return (search + int(sustained[0])) * width, (search + int(sustained[-1]) + 3) * width


def record_microphone(cancel, *, device=None, tell=print, finish_event=None, automatic=False):
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        raise SpeechUnavailable("The microphone audio backend is unavailable.") from None
    try:
        info = sd.query_devices(device, kind="input")
        if any(name in info["name"].casefold() for name in ("loopback", "stereo mix", "what u hear")):
            raise SpeechUnavailable("Select a microphone in Windows sound settings instead of a playback input.")
        sd.check_input_settings(device=device, samplerate=RATE, channels=1, dtype="int16")
        finish = {} if finish_event is None else {"finish_event": finish_event}
        if automatic:
            finish.update(automatic=True, speech_detector=command_speech_bounds)
        pcm, timing = capture_with_ready(device, sd, "", tell=tell, cancel=cancel, require_enter=True, **finish)
    except sd.PortAudioError:
        raise SpeechUnavailable("Microphone unavailable or 16 kHz capture could not start.") from None
    except ValueError as exc:
        raise SpeechUnavailable(str(exc)) from None
    if cancel.is_set():
        raise InterruptedError
    # Include the buffered lead-in so the detector has a noise-floor reference.
    if command_speech_bounds(pcm, timing["frames_at_speak"]) is None:
        raise NoSpeechDetected("No speech detected during the command window. Check the Windows input device or try Talk.")
    return SpeechTurn(pcm)


def local_speech(turn, cancel):
    if cancel.is_set():
        return SpeechResult(status="cancelled")
    from core import stt

    # STT owns admission, provider fallback, and the local admission lease.
    text = stt.transcribe_pcm(turn.pcm, sample_rate=RATE, cancel_event=cancel, allow_cloud=False).strip()
    if cancel.is_set():
        return SpeechResult(status="cancelled")
    if text:
        return SpeechResult(text, "ok")
    snapshot = stt.get_stt_status()
    state = snapshot.get("state")
    if state == stt.STTState.UNAVAILABLE.value:
        reason = snapshot.get("reason") or ""
        detail = (
            "Local STT was denied because the model profile is uncharacterized."
            if "uncharacterized" in reason else "Local STT could not obtain resource admission."
        )
        return SpeechResult(status="unavailable", detail=detail)
    if state == stt.STTState.FAILED.value:
        return SpeechResult(status="failed")
    return SpeechResult(status="no transcript")


def configured_groq_microphone_speech(local=None, *, authorized_model=None):
    from core import groq_stt, providers

    model = groq_stt.configured_model(providers._load_settings())
    if authorized_model is not None and authorized_model != model:
        raise SpeechUnavailable("Groq STT model changed. Reopen Jarvis to review audio consent.")
    if not model or not providers._get_groq_key():
        raise SpeechUnavailable("Groq microphone transcription requires a model and GROQ_API_KEY.")

    def transcribe(turn, cancel):
        if local is not None and not cancel.is_set():
            try:
                result = local(turn, cancel)
                if result.status == "cancelled" or (result.status == "ok" and result.text.strip()):
                    return result
            except InterruptedError:
                raise
            except Exception:
                pass  # This session explicitly authorizes cloud speech when local recognition fails.
        if cancel.is_set():
            raise InterruptedError
        try:
            result = groq_stt.transcribe_command_pcm(turn.pcm, RATE, authorized_preview_model=model,
                                                     cancel_event=cancel)
        except groq_stt.GroqSTTError as exc:
            if cancel.is_set():
                raise InterruptedError from None
            raise SpeechUnavailable(str(exc)) from None
        if cancel.is_set():
            raise InterruptedError
        return SpeechResult(result.text, "ok" if result.text else "no transcript", "Groq")

    return model, transcribe
