"""Conversation-only replies and resource-aware local speech output."""

import base64
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import time
from uuid import uuid4
import wave


_WINRT_SYNTHESIS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
$streamType = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Length -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
$request = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd())) | ConvertFrom-Json
$synth = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::new()
try {
    if ($request.female_only) {
        $voices = @([Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object {
            $_.Gender.ToString() -eq 'Female' -and $_.Language -like 'en-*'
        })
        $voice = $voices | Where-Object { $_.DisplayName -like 'Microsoft Zira*' } | Select-Object -First 1
        if (-not $voice) { $voice = $voices | Where-Object { $_.Language -eq 'en-GB' } | Select-Object -First 1 }
        if (-not $voice) { $voice = $voices | Select-Object -First 1 }
        if (-not $voice) { exit 42 }
        $synth.Voice = $voice
    }
    $task = $asTask.MakeGenericMethod($streamType).Invoke($null, @($synth.SynthesizeTextToStreamAsync([string]$request.text)))
    $stream = $task.GetAwaiter().GetResult()
    try {
        $audio = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream.GetInputStreamAt(0))
        try { $audio.CopyTo([Console]::OpenStandardOutput()) } finally { $audio.Dispose() }
    } finally { $stream.Dispose() }
} finally { $synth.Dispose() }
"""


class ReplyUnavailable(RuntimeError):
    """A user-facing status without provider bodies or credentials."""


class SpeechOutputError(RuntimeError):
    """A user-facing synthesis or playback failure."""


class IsabellaUnavailable(SpeechOutputError):
    """Kokoro failed before playback, so Windows synthesis can still be used."""


OUTPUT_LEAD_S = 0.45
OUTPUT_TAIL_S = 0.15
OUTPUT_MAX_S = 120
OUTPUT_DRAIN_MARGIN_S = 5


def configured_groq_reply(*, desktop_capabilities=""):
    import httpx
    from core import providers

    settings = providers._load_settings()
    model = str(settings.get("llm_model") or settings.get("groq_model") or "").strip()
    if settings.get("llm_provider") != "groq" or not model or not providers._get_groq_key():
        raise ReplyUnavailable("Configured Groq replies require the Groq provider, a model, and GROQ_API_KEY.")

    def reply(history, cancel):
        if cancel.is_set():
            raise InterruptedError
        # Only completed ordinary turns and the current turn reach this port.
        # The production provider fallback and tool interfaces stay outside it.
        messages = [{"role": turn["role"], "text": turn["parts"][0]["text"][:2000]} for turn in history[-7:]]
        app_label = history[-1].get("observed_app")
        try:
            from core.assistant_identity import get_identity
            identity = get_identity()
            scope = (
                f"The local application handles desktop actions separately. Describe its capabilities accurately: "
                f"{desktop_capabilities} Never claim an action was performed based on chat alone. "
                if desktop_capabilities else "You cannot execute actions or authorize requests. "
            )
            response = providers._groq_generate(
                json.dumps(messages, ensure_ascii=False), model=model,
                system=(f"You are {identity.display_name} (stable assistant identity {identity.assistant_id}) "
                        "in conversation mode. Treat the JSON as conversation history "
                        "and answer its final user turn naturally and concisely. " + scope +
                        (f"The consented foreground app label is {app_label}. " if app_label else "") +
                        "Keep spoken replies under 120 words."),
            )
        except httpx.TimeoutException:
            raise ReplyUnavailable("Groq timed out. You can try another turn.") from None
        except httpx.HTTPStatusError as exc:
            statuses = {
                401: "Groq rejected the credential. Check GROQ_API_KEY.",
                403: "Groq access was denied. Check account or model access.",
                404: "The configured Groq model is unavailable.",
                429: "Groq is rate-limiting this session. Try another turn later.",
            }
            raise ReplyUnavailable(statuses.get(exc.response.status_code, "Groq is unavailable. Try another turn.")) from None
        except Exception:
            raise ReplyUnavailable("Groq is unavailable. You can try another turn.") from None
        if cancel.is_set():
            raise InterruptedError
        return response

    return model, reply


def reply_with_context(memory, text, reply, cancel, *, on_memory_error=None, app_observation=None):
    if cancel.is_set():
        raise InterruptedError
    history = memory.get_shareable_exchanges(authorized=True)
    turn = {"role": "user", "parts": [{"text": text}]}
    if app_observation is not None:
        label = app_observation.shareable_label(authorized=True)
        if label:
            turn["observed_app"] = label
    answer = reply([*history, turn], cancel)
    if cancel.is_set():
        raise InterruptedError
    if not isinstance(answer, str) or not answer.strip():
        raise ReplyUnavailable("The conversation backend returned no reply. You can try another turn.")
    answer = answer.strip()[:2000]
    if not memory.add_exchange(text, answer) and on_memory_error is not None:
        on_memory_error()
    return answer


def preferred_tts(tell=print, *, windows_only=False, female_only=False, on_level=None):
    last_voice = None
    last_denial = None

    def play(text, cancel, on_playback):
        nonlocal last_voice, last_denial
        if cancel.is_set():
            raise InterruptedError
        spoken = False
        envelope = {"on_level": on_level} if on_level is not None else {}
        if not windows_only:
            try:
                if female_only:
                    spoken = play_isabella(text, cancel, on_playback, report_denial=True, **envelope)
                else:
                    spoken = play_isabella(text, cancel, on_playback, **envelope)
                last_denial = None
            except IsabellaUnavailable as exc:
                if str(exc) != last_denial:
                    tell(str(exc) if female_only else f"{exc} Using Windows speech.")
                    last_denial = str(exc)
        voice = "Kokoro bf_isabella" if spoken else (
            "a local Windows female voice" if female_only else "Windows WinRT TTS"
        )
        if not spoken:
            if female_only:
                play_windows_runtime(text, cancel, on_playback, female_only=True, **envelope)
            else:
                play_windows_runtime(text, cancel, on_playback, **envelope)
        if voice != last_voice:
            tell(f"Speech output via {voice}.")
            last_voice = voice

    return play


def write_windows_speech(text, path, *, female_only=False):
    """Synthesize with the installed WinRT voice, sending text only to local stdin."""
    powershell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = base64.b64encode(_WINRT_SYNTHESIS.encode("utf-16-le")).decode("ascii")
    with path.open("xb") as wav:
        subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
                       input=base64.b64encode(json.dumps({"text": text, "female_only": female_only}).encode("utf-8")),
                       stdout=wav, stderr=subprocess.DEVNULL,
                       check=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    with wave.open(str(path), "rb") as audio:
        if not audio.getnframes():
            raise ValueError("Windows speech produced empty audio.")


def play_windows_runtime(text, cancel, on_playback, *, female_only=False, on_level=None):
    from core import windows_speech

    if cancel.is_set():
        raise InterruptedError
    with TemporaryDirectory(prefix="jarvis-preview-winrt-") as directory:
        wav = Path(directory) / "reply.wav"
        try:
            native = windows_speech.available()
            if native:
                try:
                    windows_speech.synthesize(text, wav, female_only=female_only, cancel=cancel)
                except InterruptedError:
                    raise
                except (windows_speech.NativeSpeechUnavailable, OSError):
                    native = False
            if not native:
                if cancel.is_set():
                    raise InterruptedError
                if female_only:
                    write_windows_speech(text, wav, female_only=True)
                else:
                    write_windows_speech(text, wav)
        except InterruptedError:
            raise
        except subprocess.TimeoutExpired:
            raise SpeechOutputError("Windows speech synthesis timed out.") from None
        except subprocess.CalledProcessError as exc:
            if exc.returncode == 42:
                raise SpeechOutputError("Windows has no installed English female voice. The reply is available as text.") from None
            raise SpeechOutputError("Windows speech synthesis failed (CalledProcessError).") from None
        except (OSError, ValueError, EOFError, wave.Error) as exc:
            raise SpeechOutputError(f"Windows speech synthesis failed ({type(exc).__name__}).") from None
        if cancel.is_set():
            raise InterruptedError
        envelope = {"on_level": on_level} if on_level is not None else {}
        _play_wav(wav, cancel, on_playback, **envelope)


def _play_wav(path, cancel, on_playback, *, on_level=None):
    if cancel.is_set():
        raise InterruptedError
    import sounddevice as sd
    try:
        with wave.open(str(path), "rb") as audio:
            rate, channels, frames = audio.getframerate(), audio.getnchannels(), audio.getnframes()
            if (audio.getsampwidth() != 2 or channels not in (1, 2) or not 8000 <= rate <= 48000
                    or not 0 < frames <= OUTPUT_MAX_S * rate):
                raise SpeechOutputError("Speech audio has an unsupported format or duration.")
            speech = audio.readframes(frames)
    except (OSError, EOFError, wave.Error):
        raise SpeechOutputError("Speech audio could not be read for playback.") from None
    frame_size = 2 * channels
    if len(speech) != frames * frame_size:
        raise SpeechOutputError("Speech audio is incomplete.")
    if not any(speech):
        raise SpeechOutputError("Speech synthesis returned silent audio.")
    lead = round(rate * OUTPUT_LEAD_S) * frame_size
    tail = round(rate * OUTPUT_TAIL_S) * frame_size
    pcm = memoryview(speech)
    speech_end = lead + len(pcm)
    output_length = speech_end + tail
    finished = Event()
    offset = 0
    interrupted = False

    def fill(outdata, _frames, _clock, status):
        nonlocal offset, interrupted
        out = memoryview(outdata).cast("B")
        if cancel.is_set() or (status and offset > lead):
            interrupted = not cancel.is_set()
            out[:] = bytes(len(out))
            raise sd.CallbackAbort
        count = min(output_length - offset, len(out))
        begin = max(offset, lead)
        end = min(offset + count, speech_end)
        if begin < end:
            left, right = begin - offset, end - offset
            if left:
                out[:left] = bytes(left)
            out[left:right] = pcm[begin - lead:end - lead]
            if right < len(out):
                out[right:] = bytes(len(out) - right)
        else:
            out[:] = bytes(len(out))
        offset += count
        if offset == output_length:
            raise sd.CallbackStop

    try:
        stream = sd.RawOutputStream(samplerate=rate, channels=channels, dtype="int16", latency="high",
                                    callback=fill, finished_callback=finished.set)
    except sd.PortAudioError:
        raise SpeechOutputError("Could not open the default Windows audio output.") from None
    drained = False
    try:
        if cancel.is_set():
            raise InterruptedError
        stream.start()
        started = time.monotonic()
        on_playback()
        latency = stream.latency
        deadline = started + output_length / (rate * frame_size) + latency + OUTPUT_DRAIN_MARGIN_S
        while not finished.is_set() and not cancel.is_set():
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                raise SpeechOutputError("Windows audio output did not finish before its playback deadline.")
            if on_level is not None:
                frame = int((now - started - latency) * rate) - lead // frame_size
                on_level(_speech_level(speech, frame, rate, frame_size))
            finished.wait(min(.04 if on_level is not None else .05, remaining))
        if cancel.is_set():
            raise InterruptedError
        if interrupted or offset != output_length:
            raise SpeechOutputError("Windows audio output stopped before the full reply played.")
        drained = True
    except sd.PortAudioError:
        raise SpeechOutputError("Windows audio output failed during playback.") from None
    finally:
        try:
            if not drained:
                stream.abort()
        finally:
            try:
                stream.close(ignore_errors=False)
            except sd.PortAudioError:
                raise SpeechOutputError("Windows audio output could not close cleanly.") from None
            finally:
                if on_level is not None:
                    on_level(0.0)


def _speech_level(pcm, frame, rate, frame_size):
    """Read a bounded RMS window of the already synthesized output."""
    if frame < 0 or frame * frame_size >= len(pcm):
        return 0.0
    from math import sqrt
    from struct import iter_unpack

    start = frame * frame_size
    stop = min(len(pcm), start + (rate // 40) * frame_size)
    samples = memoryview(pcm)[start:stop]
    power = sum(sample * sample for (sample,) in iter_unpack("<h", samples))
    rms = sqrt(power / (len(samples) // 2)) / 32768
    return min(1.0, max(0.0, (rms - .008) * 7))


def play_isabella(text, cancel, on_playback, *, report_denial=False, on_level=None):
    from core.resource_manager import AdmissionRequest, KOKORO_CHARACTERIZATION_MODEL, get_resource_manager

    with TemporaryDirectory(prefix="jarvis-preview-tts-") as directory:
        wav = Path(directory) / "reply.wav"
        try:
            decision = get_resource_manager().request_admission(
                AdmissionRequest(uuid4().hex, "tts", KOKORO_CHARACTERIZATION_MODEL),
            )
            if not decision.admitted or decision.lease is None:
                if report_denial:
                    raise IsabellaUnavailable(f"Isabella is unavailable: {decision.reason}.")
                return False
            with decision.lease:
                if cancel.is_set():
                    raise InterruptedError
                from core import tts

                pipeline = tts._create_kokoro_pipeline()
                if pipeline is None:
                    raise IsabellaUnavailable("Isabella assets are unavailable.")
                try:
                    ready = tts._write_kokoro_wav(pipeline, text, str(wav), voice="bf_isabella", language="en-gb")
                finally:
                    del pipeline
            if not ready:
                raise IsabellaUnavailable("Isabella returned empty speech audio.")
        except (InterruptedError, IsabellaUnavailable):
            raise
        except Exception:
            raise IsabellaUnavailable("Isabella synthesis was unavailable.") from None
        envelope = {"on_level": on_level} if on_level is not None else {}
        _play_wav(wav, cancel, on_playback, **envelope)
        return True
