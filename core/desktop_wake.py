"""Managed, local-only wake listening for the shared desktop microphone."""

import json
import logging
import os
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, RLock, Thread
from time import monotonic

from core.events import Event as BusEvent
from core.wake_word import keyword_recognizer

log = logging.getLogger(__name__)

def local_wake_model(spec=None):
    from core.assistant_identity import resolve_wake_model_path
    return resolve_wake_model_path(spec)


class DesktopWake:
    def __init__(self, bus, mic_lock, idle, report, readiness=None, *, resource_manager=None):
        self._bus = bus
        self._mic_lock = mic_lock
        self._idle = idle
        self._report = report
        self._readiness = readiness
        self._enabled = Event()
        self._stop = None
        self._worker = None
        self._model = None
        self._listening = False
        self._resource_manager = resource_manager
        self._startup_lock = RLock()
        self._startup_reservation = None
        from core.assistant_identity import get_identity
        self._identity = get_identity()

    def _load_model(self):
        from core.assistant_identity import load_vosk_model
        self._model, self._identity = load_vosk_model(local_wake_model)
        return self._model

    def start(self, stop_event):
        self._stop = stop_event
        self._worker = Thread(target=self._run, daemon=True, name="jarvis-desktop-wake")
        self._worker.start()

    def set_enabled(self, enabled):
        with self._startup_lock:
            if enabled and self._worker is not None and self._worker.is_alive() and self._idle() and self._model is None:
                self._reserve_startup()
            (self._enabled.set if enabled else self._enabled.clear)()

    def _reserve_startup(self):
        with self._startup_lock:
            if self._startup_reservation is None:
                if self._resource_manager is None:
                    from core.resource_manager import get_resource_manager

                    self._resource_manager = get_resource_manager()
                self._startup_reservation = self._resource_manager.reserve_wake_startup()

    def _release_startup(self):
        with self._startup_lock:
            reservation, self._startup_reservation = self._startup_reservation, None
            if reservation is not None:
                reservation.release()

    def request_stop(self):
        if self._stop is not None:
            self._stop.set()
        self._enabled.set()

    def join(self, timeout_s):
        if self._worker is not None:
            self._worker.join(timeout_s)
        return not self.health()["worker_alive"]

    def health(self):
        return {
            "worker_alive": bool(self._worker and self._worker.is_alive()),
            "listening": self._listening,
        }

    def _set_listening(self, listening):
        if self._listening != listening:
            self._listening = listening
            if self._readiness is not None:
                self._readiness(listening)

    def _run(self):
        try:
            while not self._stop.is_set():
                with self._startup_lock:
                    disabled = not self._enabled.is_set()
                    if disabled:
                        self._model = None
                        self._release_startup()
                if disabled:
                    self._enabled.wait(.1)
                    continue
                if self._stop.is_set():
                    return
                if not self._idle():
                    self._release_startup()
                    self._stop.wait(.05)
                    continue
                # The conversation owns the microphone through recognition and
                # playback. Shutdown must be able to stop this worker first.
                if not self._mic_lock.acquire(blocking=False):
                    self._release_startup()
                    self._stop.wait(.05)
                    continue
                try:
                    if self._stop.is_set() or not self._enabled.is_set() or not self._idle():
                        continue
                    if self._model is None:
                        self._reserve_startup()
                        try:
                            self._load_model()
                        finally:
                            self._release_startup()
                    detected = self._enabled.is_set() and self._idle() and not self._stop.is_set() and self._listen()
                except Exception as exc:
                    self._enabled.clear()
                    self._model = None
                    if isinstance(exc, FileNotFoundError):
                        reason = "No cached small English Vosk model was found."
                    elif isinstance(exc, TimeoutError):
                        reason = "Wake listening received no microphone audio. Check the Windows default input and microphone permissions."
                    else:
                        reason = f"Wake listening is unavailable ({type(exc).__name__})."
                    self._report(reason)
                    continue
                finally:
                    self._mic_lock.release()
                if detected and not self._stop.is_set() and self._enabled.is_set() and self._idle():
                    log.info("Desktop wake word detected; handing off the microphone.")
                    self._bus.emit(BusEvent.WAKE_WORD_DETECTED, {"phrase": self._identity.wake_word.casefold()})
                    self._stop.wait(.35)  # Give the Qt ingress a chance to enqueue the turn.
        finally:
            self._model = None
            self._release_startup()

    def _listen(self):
        import sounddevice as audio

        info = audio.query_devices(None, kind="input")
        if any(name in info["name"].casefold() for name in ("loopback", "stereo mix", "what u hear")):
            raise ValueError("default audio input is a loopback")
        audio.check_input_settings(samplerate=16000, channels=1, dtype="int16")
        rec = keyword_recognizer(self._model, self._identity.wake_phrases)
        frames = Queue(maxsize=4)
        gap = Event()

        def take(data, _count, _when, status):
            try:
                if status:
                    gap.set()
                else:
                    frames.put_nowait(bytes(data))
            except Full:
                gap.set()

        try:
            with audio.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=1600, callback=take):
                frame_deadline = monotonic() + 4.
                while not self._stop.is_set() and self._enabled.is_set() and self._idle():
                    try:
                        pcm = frames.get(timeout=.05)
                    except Empty:
                        if monotonic() >= frame_deadline:
                            raise TimeoutError("No microphone frames reached the wake recognizer.")
                        continue
                    if gap.is_set():
                        gap.clear()
                        rec.Reset()
                        # An overflow leaves a mix of blocks from both sides of
                        # the discontinuity in the queue. Decode only fresh PCM.
                        for _ in range(frames.maxsize):
                            try:
                                frames.get_nowait()
                            except Empty:
                                break
                        if monotonic() >= frame_deadline:
                            raise TimeoutError("No clean microphone frames reached the wake recognizer.")
                        continue
                    frame_deadline = monotonic() + 4.
                    self._set_listening(True)
                    complete = rec.AcceptWaveform(pcm)
                    result = json.loads(rec.Result() if complete else rec.PartialResult())
                    if result.get("text" if complete else "partial", "").strip().casefold() in self._identity.wake_phrases:
                        return True
        finally:
            self._set_listening(False)
        return False

    def recognize_keywords(self, audio, phrases, cancel):
        """Use the resident wake model locally while the conversation owns the microphone."""
        model = self._model
        if model is None or not self._enabled.is_set():
            return ""
        rec = keyword_recognizer(model, phrases)
        pieces = []
        for offset in range(0, len(audio.pcm), 8000):
            if cancel.is_set():
                raise InterruptedError
            if rec.AcceptWaveform(audio.pcm[offset:offset + 8000]):
                pieces.append(json.loads(rec.Result()).get("text", ""))
        pieces.append(json.loads(rec.FinalResult()).get("text", ""))
        return " ".join(" ".join(pieces).split())
