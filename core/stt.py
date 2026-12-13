"""
core/stt.py — Local Speech-to-Text using faster-whisper.

Concept: faster-whisper uses CTranslate2-optimized Whisper models that run
~4x faster than OpenAI's original Whisper on CPU. A 5-second audio clip
transcribes in <0.5 seconds on modern hardware.

This replaces Gemini Live Audio's built-in STT which was:
1. Slow (2-5s network round-trip)
2. Inaccurate (e.g., "ओ पन Spo tif y" instead of "Open Spotify")
3. Rate-limited (20 RPM on free tier)

Pipeline: Mic audio → WAV file or PCM bytes → faster-whisper → text
Fallback: If faster-whisper unavailable → Vosk (already installed)
"""

import io
import logging
import threading
import time
import wave
import uuid
from pathlib import Path
from typing import Optional
from enum import Enum

from core.resource_manager import AdmissionRequest, get_resource_manager

log = logging.getLogger(__name__)

# ── Lazy-loaded model (load once, reuse) ────────────────────────

_whisper_model = None
_whisper_lock = threading.Lock()  # Phase 2: module-level — no lazy-init race
_stt_status_lock = threading.Lock()
_stt_status = {
    "state": "UNINITIALIZED", "provider": None, "model_id": None,
    "reason": None,
}


class STTState(str, Enum):
    UNINITIALIZED = "UNINITIALIZED"
    READY = "READY"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


def _set_stt_status(state: STTState, *, provider=None, model_id=None, reason=None) -> None:
    with _stt_status_lock:
        _stt_status.update(state=state.value, provider=provider, model_id=model_id, reason=reason)


def get_stt_status() -> dict:
    """Return safe, content-free STT availability and last-operation status."""
    with _stt_status_lock:
        return dict(_stt_status)


def _fallback_after_primary_failure(wav_source, cancel_event) -> str:
    primary = get_stt_status()
    fallback_text = _vosk_fallback_file(wav_source, cancel_event=cancel_event)
    if fallback_text or get_stt_status().get("state") == STTState.DEGRADED.value:
        return fallback_text
    if cancel_event is not None and cancel_event.is_set():
        return ""
    fallback = get_stt_status()
    _set_stt_status(
        STTState.UNAVAILABLE, provider=None, model_id=primary.get("model_id"),
        reason=(f"{primary.get('provider') or 'primary STT'} unavailable: "
                f"{primary.get('reason') or 'not available'}; Vosk fallback unavailable: "
                f"{fallback.get('reason') or 'not available'}"),
    )
    return ""


def _configured_whisper_model() -> str:
    import json
    settings_path = Path(__file__).parent.parent / "config" / "settings.json"
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        return str(settings.get("stt_model", "base"))
    except Exception:
        return "base"


def _torch_distribution_is_cpu_only() -> bool:
    """Recognize the installed CPU wheel without importing its heavyweight runtime.

    A shadowed module, missing metadata or an unrecognized version fails back
    to the original torch.cuda check rather than changing device selection.
    """
    import ast
    from importlib import metadata, util

    try:
        distribution = metadata.distribution("torch")
        spec = util.find_spec("torch")
        if spec is None or not spec.origin:
            return False
        origin = Path(spec.origin).resolve()
        if origin != Path(distribution.locate_file("torch/__init__.py")).resolve():
            return False
        version_path = origin.parent / "version.py"
        with version_path.open("rb") as source:
            content = source.read(16_385)
        if len(content) > 16_384:
            return False
        values = {}
        for node in ast.parse(content).body:
            if not isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign)):
                return False
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                key, value = node.targets[0].id, node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                key, value = node.target.id, node.value
            else:
                continue
            if key in ("__version__", "cuda"):
                if key in values or not isinstance(value, ast.Constant):
                    return False
                values[key] = value.value
        version = values.get("__version__")
        return (isinstance(version, str) and version.partition("+")[2].split(".")[0].lower() == "cpu"
                and "cuda" in values and values["cuda"] is None)
    except (metadata.PackageNotFoundError, OSError, ValueError, TypeError, SyntaxError, ImportError, RuntimeError):
        return False


def _whisper_device():
    if _torch_distribution_is_cpu_only():
        return "cpu", "int8"
    try:
        import torch
        if torch.cuda.is_available():
            log.info("CUDA detected (%s) — using GPU acceleration", torch.cuda.get_device_name(0))
            return "cuda", "float16"
    except ImportError:
        pass
    return "cpu", "int8"


def _get_model(lease, model_size: str | None = None):
    """Lazy-load the faster-whisper model on first use."""
    global _whisper_model

    if lease is None or not lease.active:
        raise RuntimeError("an active ResourceManager lease is required to load faster-whisper")

    with _whisper_lock:
        if _whisper_model is not None:
            return _whisper_model

        try:
            from faster_whisper import WhisperModel

            model_size = model_size or _configured_whisper_model()

            log.info("🎙️ Loading faster-whisper model '%s'...", model_size)
            start = time.time()

            # Preserve the existing torch-based route selection for CUDA builds.
            device, compute_type = _whisper_device()

            _whisper_model = WhisperModel(
                model_size,
                device=device,
                compute_type=compute_type,
            )

            elapsed = time.time() - start
            log.info("🎙️ faster-whisper '%s' loaded in %.1fs", model_size, elapsed)
            return _whisper_model

        except ImportError:
            log.warning("faster-whisper not installed. pip install faster-whisper")
            return None
        except Exception as e:
            log.error("Failed to load faster-whisper: %s", e)
            return None


def _run_admitted_local_model(*, model_id: str, provider: str, loader,
                              inference, cancel_event: threading.Event | None = None,
                              success_state: STTState = STTState.READY,
                              success_reason: str | None = None):
    """Run one local STT model under an exclusive, characterized lease."""
    if cancel_event is not None and cancel_event.is_set():
        _set_stt_status(STTState.CANCELLED, provider=provider, model_id=model_id,
                        reason="STT request cancelled before admission")
        return False, None, "cancelled"

    request = AdmissionRequest(uuid.uuid4().hex, "stt", model_id)
    try:
        decision = get_resource_manager().request_admission(request)
    except Exception as exc:
        _set_stt_status(STTState.FAILED, provider=provider, model_id=model_id,
                        reason=f"resource admission failed ({type(exc).__name__})")
        log.error("STT resource admission failed (%s)", type(exc).__name__)
        return False, None, "admission"

    if not decision.admitted or decision.lease is None:
        _set_stt_status(STTState.UNAVAILABLE, provider=provider, model_id=model_id,
                        reason=decision.reason)
        log.info("STT %s denied: %s", model_id, decision.reason)
        return False, None, "admission"

    # The context manager releases the lease after model load, inference,
    # exceptions, and cooperative cancellation checks.
    with decision.lease as lease:
        try:
            model = loader(lease)
        except Exception as exc:
            _set_stt_status(STTState.FAILED, provider=provider, model_id=model_id,
                            reason=f"{provider} model initialization failed ({type(exc).__name__})")
            log.error("STT %s model initialization failed (%s)", provider, type(exc).__name__)
            return False, None, "load"
        if model is None:
            _set_stt_status(STTState.FAILED, provider=provider, model_id=model_id,
                            reason=f"{provider} model initialization failed")
            return False, None, "load"
        if cancel_event is not None and cancel_event.is_set():
            _set_stt_status(STTState.CANCELLED, provider=provider, model_id=model_id,
                            reason="STT request cancelled after model initialization")
            return False, None, "cancelled"
        try:
            result = inference(model)
            if cancel_event is not None and cancel_event.is_set():
                _set_stt_status(STTState.CANCELLED, provider=provider, model_id=model_id,
                                reason="STT request cancelled during local inference")
                return False, None, "cancelled"
            _set_stt_status(success_state, provider=provider, model_id=model_id,
                            reason=success_reason)
            return True, result, "success"
        except Exception as exc:
            if isinstance(exc, InterruptedError) or (cancel_event is not None and cancel_event.is_set()):
                _set_stt_status(STTState.CANCELLED, provider=provider, model_id=model_id,
                                reason="STT request cancelled during local inference")
                return False, None, "cancelled"
            _set_stt_status(STTState.FAILED, provider=provider, model_id=model_id,
                            reason=f"{provider} operation failed ({type(exc).__name__})")
            log.error("STT %s operation failed (%s)", provider, type(exc).__name__)
            return False, None, "inference"


# ── Public API ──────────────────────────────────────────────────

# ── Intent Complexity Estimator ─────────────────────────────────

def _estimate_beam_size(
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    context_hint: Optional[str] = None,
) -> int:
    """
    Estimate optimal beam_size from audio complexity — NOT just duration.

    Concept: Audio duration alone is a poor proxy for transcription
    difficulty. "Reconfigure the Kubernetes ingress with mTLS" is 2s
    but needs beam=5 for technical vocabulary. "Uhhh open Chrome" is
    8s but beam=1 nails it. We use 4 cheap audio-level signals that
    correlate with lexical complexity:

    1. Duration   — longer audio = more words = more search needed
    2. Energy var — high variance = varied intonation = complex speech
    3. ZCR        — high zero-crossing rate = fricatives/plosives =
                    technical vocabulary ("kubectl", "TLS", "HTTPS")
    4. SNR        — low signal-to-noise = noisy environment = wider
                    beam needed to separate speech from noise

    Each signal produces a score 0.0–1.0. The weighted sum maps to:
      score < 0.35  → beam 1 (greedy, fastest)
      score < 0.65  → beam 3 (moderate search)
      score >= 0.65 → beam 5 (full search, most accurate)

    Context hint override:
      "command"   → cap at beam 3 (short commands, speed priority)
      "dictation" → floor at beam 3 (accuracy priority)

    Cost: <1ms (numpy vectorized ops on the sample array).

    Args:
        pcm_bytes:    Raw PCM int16 mono audio bytes
        sample_rate:  Sample rate in Hz
        context_hint: Optional caller hint — "command" | "dictation" | None

    Returns:
        Beam size: 1, 3, or 5
    """
    try:
        import numpy as np
    except ImportError:
        return 5  # safe default if numpy unavailable

    n_bytes = len(pcm_bytes)
    if n_bytes < 3200:  # <0.1s — trivially short
        return 1

    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
    n_samples = len(samples)
    duration_s = n_samples / sample_rate

    # ── Signal 1: Duration score (0–1) ──────────────────────
    # Sigmoid-ish mapping: <2s → low, 2-8s → mid, >8s → high
    if duration_s < 2.0:
        dur_score = 0.1
    elif duration_s < 5.0:
        dur_score = 0.3 + 0.2 * ((duration_s - 2.0) / 3.0)
    elif duration_s < 10.0:
        dur_score = 0.5 + 0.3 * ((duration_s - 5.0) / 5.0)
    else:
        dur_score = 0.9

    # ── Signal 2: Energy variance (0–1) ─────────────────────
    # Concept: Split audio into 50ms windows, compute RMS per window.
    # High variance in RMS = speaker is modulating volume/emphasis
    # (common in complex sentences with multiple clauses).
    # Monotone = simple command, varied = complex intent.
    win_size = int(0.05 * sample_rate)  # 50ms windows
    if n_samples >= win_size * 2:
        # Trim to exact multiple of window size
        n_windows = n_samples // win_size
        trimmed = samples[:n_windows * win_size].reshape(n_windows, win_size)
        rms_per_window = np.sqrt(np.mean(trimmed ** 2, axis=1))
        # Coefficient of variation (std / mean) — normalized variance
        mean_rms = np.mean(rms_per_window)
        if mean_rms > 1.0:  # avoid div/0 on silence
            cv = np.std(rms_per_window) / mean_rms
            energy_var_score = min(cv / 1.5, 1.0)  # CV > 1.5 → max
        else:
            energy_var_score = 0.0
    else:
        energy_var_score = 0.3  # too short to analyze

    # ── Signal 3: Zero-crossing rate (0–1) ──────────────────
    # Concept: ZCR counts how often the signal crosses zero per second.
    # Fricatives (s, f, sh, z) and plosives (t, k, p) have high ZCR.
    # Technical vocabulary is dense in these consonants:
    # "HTTPS", "kubectl", "TypeScript", "PostgreSQL".
    # Simple words like "open", "hey", "yeah" have lower ZCR.
    zero_crossings = np.sum(np.abs(np.diff(np.sign(samples))) > 0)
    zcr = zero_crossings / n_samples
    # Typical speech ZCR: 0.05–0.15. Technical: 0.12–0.20
    zcr_score = min(max((zcr - 0.05) / 0.15, 0.0), 1.0)

    # ── Signal 4: SNR estimate (0–1, inverted — low SNR = high score)
    # Concept: Sort absolute amplitudes. Bottom 10% ≈ noise floor.
    # Ratio of mean signal to noise floor estimates SNR.
    # Noisy environments need wider beam to separate hypotheses.
    abs_samples = np.abs(samples)
    noise_floor = np.mean(np.sort(abs_samples)[:max(n_samples // 10, 1)])
    signal_level = np.mean(abs_samples)
    if noise_floor > 1.0:
        snr_ratio = signal_level / noise_floor
        # Low SNR (<5) → high complexity score
        snr_score = min(max(1.0 - (snr_ratio - 2.0) / 15.0, 0.0), 1.0)
    else:
        snr_score = 0.1  # clean signal

    # ── Weighted combination ────────────────────────────────
    # Weights reflect predictive power (empirically tuned):
    #   Duration: 25% — still relevant but not dominant
    #   Energy:   25% — speech dynamics correlate with complexity
    #   ZCR:      30% — strongest signal for technical vocabulary
    #   SNR:      20% — environmental noise compensation
    complexity = (
        0.25 * dur_score
        + 0.25 * energy_var_score
        + 0.30 * zcr_score
        + 0.20 * snr_score
    )

    # ── Context hint override ───────────────────────────────
    if context_hint == "command":
        # Short imperative commands — speed priority, cap beam
        beam = 1 if complexity < 0.45 else 3
    elif context_hint == "dictation":
        # Long-form text — accuracy priority, floor beam
        beam = 3 if complexity < 0.65 else 5
    else:
        # General case
        if complexity < 0.35:
            beam = 1
        elif complexity < 0.65:
            beam = 3
        else:
            beam = 5

    log.debug(
        "Beam estimation: dur=%.2f energy=%.2f zcr=%.2f snr=%.2f "
        "→ complexity=%.2f → beam=%d (hint=%s)",
        dur_score, energy_var_score, zcr_score, snr_score,
        complexity, beam, context_hint,
    )
    return beam


# Re-transcription confidence threshold.
# Concept: faster-whisper returns avg_logprob per segment. Values below
# this threshold indicate the greedy/narrow-beam decode is uncertain.
# We re-decode with beam=5 to get a more reliable result.
# Typical values: confident speech = -0.2 to -0.5, uncertain = < -0.8
_CONFIDENCE_RE_DECODE_THRESHOLD = -0.8


def _transcribe_file_with_model(model, wav_path: str, context_hint: Optional[str]) -> str:
    start = time.time()
    try:
        import wave as _wav
        with _wav.open(str(wav_path), "rb") as wf:
            raw_pcm = wf.readframes(wf.getnframes())
            sample_rate = wf.getframerate()
    except Exception:
        raw_pcm, sample_rate = b"", 16000
    beam = _estimate_beam_size(raw_pcm, sample_rate, context_hint)
    segments, info = model.transcribe(
        wav_path, beam_size=beam, language="en", vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
    )
    seg_list = list(segments)
    text = " ".join(seg.text.strip() for seg in seg_list).strip()
    if beam < 5 and seg_list:
        avg_lp = sum(s.avg_logprob for s in seg_list) / len(seg_list)
        if avg_lp < _CONFIDENCE_RE_DECODE_THRESHOLD:
            log.info("Low confidence (avg_logprob=%.2f), re-decoding beam=5", avg_lp)
            segments2, _ = model.transcribe(
                wav_path, beam_size=5, language="en", vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
            )
            seg_list2 = list(segments2)
            text2 = " ".join(s.text.strip() for s in seg_list2).strip()
            if seg_list2 and sum(s.avg_logprob for s in seg_list2) / len(seg_list2) > avg_lp:
                text, beam = text2, 5
    log.info("STT: '%s' (%.1fs, beam=%d, lang=%s, prob=%.2f)",
             text[:80], time.time() - start, beam, info.language, info.language_probability)
    return text


def transcribe_file(wav_path: str, context_hint: Optional[str] = None,
                    cancel_event: threading.Event | None = None) -> str:
    """Transcribe WAV with admitted lazy faster-whisper or admitted Vosk fallback."""
    model_size = _configured_whisper_model()
    ok, text, phase = _run_admitted_local_model(
        model_id=f"faster-whisper:{model_size}", provider="faster-whisper",
        loader=lambda lease: _get_model(lease, model_size),
        inference=lambda model: _transcribe_file_with_model(model, wav_path, context_hint),
        cancel_event=cancel_event,
    )
    if ok:
        return text
    if phase == "cancelled":
        return ""
    return _fallback_after_primary_failure(wav_path, cancel_event)


def transcribe_pcm(
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    context_hint: Optional[str] = None,
    cancel_event: threading.Event | None = None,
    *,
    allow_cloud: bool = False,
) -> str:
    """Transcribe PCM locally first; cloud is allowed only for opted-in command audio."""
    if not pcm_bytes or len(pcm_bytes) < 1600:
        return ""

    def infer(model):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes)
        buf.seek(0)
        start = time.time()
        beam = _estimate_beam_size(pcm_bytes, sample_rate, context_hint)
        segments, info = model.transcribe(
            buf, beam_size=beam, language="en", vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
        )
        seg_list = list(segments)
        text = " ".join(seg.text.strip() for seg in seg_list).strip()
        if beam < 5 and seg_list:
            avg_lp = sum(s.avg_logprob for s in seg_list) / len(seg_list)
            if avg_lp < _CONFIDENCE_RE_DECODE_THRESHOLD:
                log.info("Low confidence (avg_logprob=%.2f), re-decoding beam=5", avg_lp)
                buf.seek(0)
                segments2, _ = model.transcribe(
                    buf, beam_size=5, language="en", vad_filter=True,
                    vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
                )
                seg_list2 = list(segments2)
                text2 = " ".join(s.text.strip() for s in seg_list2).strip()
                if seg_list2 and sum(s.avg_logprob for s in seg_list2) / len(seg_list2) > avg_lp:
                    text, beam = text2, 5
        log.info("STT (PCM in-memory, beam=%d) finished in %.1fs; has transcript=%s",
                 beam, time.time() - start, bool(text))
        return text

    model_size = _configured_whisper_model()
    ok, text, phase = _run_admitted_local_model(
        model_id=f"faster-whisper:{model_size}", provider="faster-whisper",
        loader=lambda lease: _get_model(lease, model_size), inference=infer,
        cancel_event=cancel_event,
    )
    if ok:
        return text
    if phase == "inference" or phase == "cancelled":
        if phase == "cancelled" or not allow_cloud:
            return ""
        return _transcribe_cloud_command(pcm_bytes, sample_rate)
    # Preserve the existing initialization fallback. Vosk gets its own profile
    # and lease; it is not treated as free because it is smaller than Whisper.
    if cancel_event is not None and cancel_event.is_set():
        return ""
    with io.BytesIO() as fallback:
        with wave.open(fallback, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes)
        fallback.seek(0)
        fallback_text = _fallback_after_primary_failure(fallback, cancel_event)
        fallback_state = get_stt_status().get("state")
        if fallback_text or fallback_state == STTState.DEGRADED.value:
            return fallback_text
        if not allow_cloud or (cancel_event is not None and cancel_event.is_set()):
            return ""
        return _transcribe_cloud_command(pcm_bytes, sample_rate)


def _transcribe_cloud_command(pcm_bytes: bytes, sample_rate: int) -> str:
    """Use the explicitly enabled Groq route for one already recorded command."""
    try:
        from core.groq_stt import GroqSTTError, transcribe_command_pcm
        result = transcribe_command_pcm(pcm_bytes, sample_rate)
    except Exception as exc:
        if exc.__class__.__name__ == "GroqSTTError":
            reason = str(exc)
        else:
            reason = f"cloud STT failed ({type(exc).__name__})"
        _set_stt_status(STTState.UNAVAILABLE, provider="groq", model_id="whisper-large-v3-turbo",
                        reason=reason)
        log.info("Groq STT unavailable: %s", reason)
        return ""
    _set_stt_status(STTState.READY, provider=result.provider, model_id=result.model,
                    reason="cloud transcription completed")
    return result.text


# ── Vosk Fallback ───────────────────────────────────────────────

# Cached Vosk model (Phase 2: avoid ~1-2s reload per fallback call)
_vosk_model = None
_vosk_lock = threading.Lock()


def _vosk_fallback_file(wav_source, *, cancel_event: threading.Event | None = None) -> str:
    """Run cached Vosk fallback only after its own model admission succeeds."""
    global _vosk_model

    def load_vosk(_lease):
        global _vosk_model
        import vosk
        vosk.SetLogLevel(-1)
        with _vosk_lock:
            if _vosk_model is None:
                _vosk_model = vosk.Model(lang="en-us")
        return _vosk_model

    def decode(model):
        import json as _json
        import vosk
        with wave.open(wav_source, "rb") as wf:
            recognizer = vosk.KaldiRecognizer(model, wf.getframerate())
            recognizer.SetWords(True)
            results = []
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Vosk transcription cancelled")
                data = wf.readframes(4000)
                if not data:
                    break
                if recognizer.AcceptWaveform(data):
                    results.append(_json.loads(recognizer.Result()).get("text", ""))
            results.append(_json.loads(recognizer.FinalResult()).get("text", ""))
        text = " ".join(result for result in results if result).strip()
        log.info("STT (Vosk fallback) completed; has transcript=%s", bool(text))
        return text

    ok, text, _phase = _run_admitted_local_model(
        model_id="vosk:en-us", provider="vosk", loader=load_vosk,
        inference=decode, cancel_event=cancel_event,
        success_state=STTState.DEGRADED, success_reason="using Vosk fallback",
    )
    return text if ok else ""
