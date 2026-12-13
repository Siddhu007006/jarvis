"""Managed desktop turn adapter for the existing conversation and action paths."""

from queue import Full, Queue
import logging
from threading import Event, Lock, Thread
from uuid import uuid4

from core.conversation_ports import ReplyUnavailable, SpeechOutputError, reply_with_context
from core.intent_router import IntentRouter
from core.speech_input import NoSpeechDetected, SpeechResult, SpeechUnavailable, local_speech, record_microphone
from core.approval import ApprovalDecisionType, ApprovalState
from core.voice_approval import ApprovalPresentation, VoiceApprovalCoordinator


_SESSION_STOP_PHRASES = {"cancel", "stop listening", "that's all", "that is all"}
_LOCAL_OBSERVATION_PHRASES = {
    "what can you do", "battery status", "volume level", "list open apps", "where is black prince",
}
log = logging.getLogger(__name__)


class DesktopConversation:
    def __init__(self, *, state, memory, tools, reply_factory, speak, publish, complete,
                 capture=None, transcribe=None, mic_lock=None, voice_problem=None):
        self._state = state
        self._memory = memory
        self._tools = tools
        self._reply_factory = reply_factory
        self._reply = None
        self._speak = speak
        self._publish = publish
        self._complete = complete
        self._voice_problem = voice_problem
        self._router = IntentRouter()
        self._queue = Queue(maxsize=1)
        self._lock = Lock()
        self._stop = None
        self._worker = None
        self._cancel = None
        self._capture = capture if capture is not None else record_microphone
        self._transcribe = transcribe if transcribe is not None else local_speech
        self._mic_lock = mic_lock if mic_lock is not None else Lock()
        self._wake_recognizer = None

    def set_wake_recognizer(self, recognize):
        self._wake_recognizer = recognize

    def idle(self):
        with self._lock:
            return self._cancel is None and self._stop is not None and not self._stop.is_set()

    def start(self, stop_event):
        self._stop = stop_event
        self._worker = Thread(target=self._run, name="jarvis-desktop-turn", daemon=True)
        self._worker.start()

    def request_stop(self):
        if self._stop is None:
            return
        self._stop.set()
        self.cancel()
        try:
            self._queue.put_nowait(None)
        except Full:
            pass  # The worker checks the stop flag before any queued turn.

    def join(self, timeout_s):
        if self._worker is not None:
            self._worker.join(timeout_s)
        return not self.health()["worker_alive"]

    def health(self):
        return {"worker_alive": bool(self._worker and self._worker.is_alive())}

    def submit(self, text, *, allow_groq, speak, app_observation=None):
        text = text.strip()[:2000]
        return bool(text) and self._enqueue(text, allow_groq, speak, None, None, app_observation)

    def submit_voice(self, finish, *, allow_groq, speak, cloud_speech, app_observation=None):
        return self._enqueue(None, allow_groq, speak, finish, cloud_speech, app_observation)

    def _enqueue(self, text, allow_groq, speak, finish, cloud_speech, app_observation):
        with self._lock:
            if self._cancel is not None or self._stop is None or self._stop.is_set():
                return False
            self._cancel = Event()
            self._queue.put_nowait((text, allow_groq, speak, self._cancel, finish, cloud_speech,
                                    app_observation if allow_groq else None))
        return True

    def cancel(self):
        with self._lock:
            if self._cancel is not None:
                self._cancel.set()

    def _run(self):
        try:
            self._run_turns()
        finally:
            if not self._memory.flush_pending():
                log.warning("The desktop worker stopped with unsaved conversation history.")

    def _run_turns(self):
        while not self._stop.is_set():
            work = self._queue.get()
            if work is None or self._stop.is_set():
                return
            text, allow_groq, speak, cancel, finish, cloud_speech, app_observation = work
            try:
                with self._mic_lock:
                    automatic = text is None and finish is None
                    for index in range(3 if automatic else 1):
                        try:
                            continuing = self._turn(text, allow_groq, speak, cancel, finish, cloud_speech,
                                                    app_observation)
                        except NoSpeechDetected:
                            if index != 0:
                                from core.assistant_identity import get_identity
                                self._publish("Status", f"Voice session ended. Say {get_identity().wake_word} to start again.")
                                break
                            raise
                        if not continuing:
                            break
            except InterruptedError:
                if not self._stop.is_set():
                    self._publish("Status", "Turn cancelled.")
            except (ReplyUnavailable, SpeechUnavailable) as exc:
                self._state.set_state("ERROR", "Unavailable")
                self._publish("Status", str(exc))
                if text is None and self._voice_problem is not None and not self._stop.is_set():
                    self._voice_problem()
            except Exception as exc:
                self._state.set_state("ERROR", "Turn failed")
                self._publish("Status", f"Could not complete the turn ({type(exc).__name__}).")
                if text is None and self._voice_problem is not None and not self._stop.is_set():
                    self._voice_problem()
            finally:
                self._state.set_state("IDLE")
                with self._lock:
                    self._cancel = None
                if not self._stop.is_set():
                    self._complete()

    def _turn(self, text, allow_groq, speak, cancel, finish, cloud_speech, app_observation):
        if cancel.is_set():
            raise InterruptedError
        voice = text is None
        if voice:
            audio = self._listen(cancel, finish)
            self._state.set_state("PROCESSING", "Recognizing speech")
            try:
                speech = self._transcribe(audio, cancel)
            except InterruptedError:
                raise
            except Exception:
                speech = SpeechResult(status="failed")
            if cancel.is_set() or speech.status == "cancelled":
                raise InterruptedError
            if speech.status != "ok" or not speech.text.strip():
                phrases = _SESSION_STOP_PHRASES | _LOCAL_OBSERVATION_PHRASES
                observed = self._wake_recognizer(audio, sorted(phrases), cancel) if self._wake_recognizer else ""
                if observed in _SESSION_STOP_PHRASES:
                    raise InterruptedError
                if observed in _LOCAL_OBSERVATION_PHRASES:
                    speech = SpeechResult(observed, "ok", "offline keywords")
                elif cloud_speech:
                    self._state.set_state("PROCESSING", "Transcribing with Groq")
                    try:
                        speech = cloud_speech(audio, cancel)
                    except SpeechUnavailable as exc:
                        raise SpeechUnavailable(f"{exc} You can type your request.") from None
                elif speech.status in {"unavailable", "failed"}:
                    detail = speech.detail or "Local speech recognition is unavailable."
                    raise SpeechUnavailable(f"{detail} Groq microphone audio is off. You can type your request "
                                            "or explicitly allow Groq audio in the panel.")
            if cancel.is_set() or speech.status == "cancelled":
                raise InterruptedError
            text = speech.text.strip()[:2000]
            if speech.status != "ok" or not text:
                provider = speech.provider or "Local speech recognition"
                raise SpeechUnavailable(f"{provider} returned no transcript. Try again or type your request.")
            from core.assistant_identity import get_identity
            identity = get_identity()
            stop_phrases = _SESSION_STOP_PHRASES | {
                f"{ending} {name}" for name in (identity.wake_word, identity.display_name,
                                                 *identity.wake_aliases, *identity.name_aliases)
                for ending in ("goodbye", "bye")
            }
            if text.casefold().strip(".!? ") in stop_phrases:
                raise InterruptedError
            self._publish("You (voice)", text)
        self._state.set_state("PROCESSING", "Thinking")
        intent = self._router.route_desktop(text)
        if intent:
            approve = (lambda provider, request, label: self._confirm_by_voice(provider, request, label, cancel)) if voice and speak else None
            answer = self._tools.handle(*intent, cancel, turn_id=str(uuid4()), approve_voice=approve)
            if cancel.is_set():
                from core.assistant_identity import assistant_name
                self._publish(assistant_name(), answer)
                raise InterruptedError
        elif allow_groq:
            if self._reply is None:
                _, self._reply = self._reply_factory()
            answer = reply_with_context(
                self._memory, text, self._reply, cancel,
                app_observation=app_observation,
                on_memory_error=lambda: self._publish(
                    "Status", "Conversation history could not be saved. This reply is available in the current session."
                ),
            )
        else:
            answer = "Enable Groq text replies to chat. Ask ‘what can you do?’ for local capabilities."
        if cancel.is_set():
            raise InterruptedError
        from core.assistant_identity import assistant_name
        self._publish(assistant_name(), answer)
        if speak:
            try:
                self._say(answer, cancel)
            except InterruptedError:
                raise
            except SpeechOutputError as exc:
                self._publish("Status", f"Speech output unavailable. {exc}")
                return False
            except Exception as exc:
                self._publish("Status", f"Speech output unavailable ({type(exc).__name__}).")
                return False
        return voice and speak and not cancel.is_set()

    def _listen(self, cancel, finish=None):
        self._state.set_state("LISTENING", "Starting microphone")
        endpoint = {"automatic": True} if finish is None else {"finish_event": finish}
        return self._capture(cancel, tell=lambda cue: self._state.set_state("LISTENING", cue), **endpoint)

    def _say(self, text, cancel):
        self._speak(text, cancel, lambda: self._state.set_state("SPEAKING", "Speaking"))

    def _confirm_by_voice(self, provider, request, label, cancel):
        phrases = ("confirm close", "no", "cancel")
        terminal = []
        approved = False

        def announce(message):
            if not terminal:
                from core.assistant_identity import assistant_name
                self._publish(assistant_name(), message)
                self._say(message, cancel)

        coordinator = VoiceApprovalCoordinator(
            provider, speak=announce, on_terminal=terminal.append, require_exact_phrase=True,
            clarify=lambda _: announce("Say confirm close to approve this window, or no to decline."),
        )
        presentation = ApprovalPresentation(
            operation_description="closing a window", target_description=label,
            impact_summary="The app may ask you to save your work.", reversible=False,
            information_leaves_device=False, exact_approval_phrases=(phrases[0],),
        ).bind_to(request)
        try:
            pending = coordinator.begin(request, presentation)
            for _ in range(2):
                audio = self._listen(cancel)
                self._state.set_state("PROCESSING", "Checking confirmation")
                text = self._wake_recognizer(audio, phrases, cancel) if self._wake_recognizer else ""
                if not text:
                    local = self._transcribe(audio, cancel)
                    if local.status != "ok":
                        self._publish("Status", "Local confirmation could not be recognized. Type a new request to use the review dialog.")
                        break
                    text = local.text
                if cancel.is_set():
                    break
                result = coordinator.handle_recognition(
                    text, request_id=pending.request_id, interaction_ref=pending.interaction_ref,
                )
                if result.decision == ApprovalDecisionType.APPROVE:
                    approved = not cancel.is_set()
                    return approved
                if result.decision == ApprovalDecisionType.DENY:
                    break
        except (SpeechOutputError, SpeechUnavailable, InterruptedError):
            self._publish("Status", "Voice confirmation ended before authorization.")
        finally:
            if coordinator.active_request_id:
                coordinator.cancel_active()
            if not approved and terminal and terminal[-1].state == ApprovalState.APPROVED:
                provider.revoke(request.request_id)
        return False
