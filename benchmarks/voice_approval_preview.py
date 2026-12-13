"""Opt-in local voice approval preview driven by typed transcripts."""

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as TurnCancellation
from unittest.mock import patch
from uuid import uuid4
import wave

from benchmarks.conversation_preview_io import (
    SpeechProvider, SpeechResult, SpeechTurn, SpeechUnavailable, local_speech, read_turn, record_microphone,
)
from benchmarks.conversation_preview_live import configured_groq_microphone_speech
from core import state as presence
from core.approval import ApprovalDecisionType, ApprovalRequest, DurableApprovalProvider
from core.conversation_ports import ReplyUnavailable, SpeechOutputError, configured_groq_reply, preferred_tts, reply_with_context
from core.events import Event, EventBus
from core.execution_outcome import ExecutionPhase, ExecutionSignal
from core.intent_router import IntentRouter
from core.memory import ContextMemory
from core.task_contract import ActionClassification, ExecutionLocation, TaskRecord, TaskStep
from core.task_lifecycle_adapter import TaskLifecycleAdapter
from core.task_store import SQLiteTaskStore
from core.voice_approval import ApprovalPresentation, VoiceApprovalCoordinator


def preview(*, read=input, tell=print, conversation=False, speech: SpeechProvider | None = None,
            reply=None, tts=None, cancel_event=None, capture=None, microphone_speech: SpeechProvider | None = None):
    """Run one opt-in session; reply receives ordinary turns and has no action hooks."""
    cancel = cancel_event if cancel_event is not None else TurnCancellation()
    with TemporaryDirectory(prefix="jarvis-approval-preview-") as directory:
        store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
        try:
            session = f"preview-{uuid4().hex}"
            operation = "set_volume_precise"
            task = store.create_task(TaskRecord.create(
                task_id=str(uuid4()), execution_location=ExecutionLocation.DEVICE_BOUND,
                owner_id="preview-device", fencing_token=1, authorization_ref=f"local-request:{uuid4()}",
                steps=(TaskStep("1", operation),),
            ))
            execution = str(uuid4())
            adapter = TaskLifecycleAdapter(task, store=store, execution_id=execution)
            for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                          ExecutionPhase.EXECUTION_STARTED):
                adapter.on_execution_signal(ExecutionSignal(phase, execution_id=execution, task_id=task.task_id))
            action_id = f"preview-{uuid4().hex}"
            request_data = dict(task_id=task.task_id, step_id="1", execution_id=execution, action_id=action_id,
                                operation=operation, classification=ActionClassification.REVERSIBLE,
                                policy_version="policy-v1")
            digest, target = ApprovalRequest.digest(**request_data, arguments={"level": 30},
                                                    target={"device": "preview-output"})
            now = datetime.now(timezone.utc)
            request = ApprovalRequest(**request_data, request_id=str(uuid4()), request_digest=digest,
                                      target_digest=target, application_session_id=session,
                                      created_at=now, expires_at=now + timedelta(minutes=2))
            presentation = ApprovalPresentation(
                operation_description="Set the demonstration output to 30 percent",
                target_description="Simulated audio output", impact_summary="Only the demo approval will be recorded.",
                reversible=True, information_leaves_device=False,
                detail_text="This preview uses a temporary task database and a simulated audio output.",
            ).bind_to(request)

            def show_details(_request, details):
                tell(details.detail_text)
                return True

            bus = EventBus()
            with patch.object(presence, "get_bus", return_value=bus):
                state = presence.StateManager()
            presence_subscription = bus.on(Event.STATE_CHANGED, lambda data: tell(f"[{data['new']}]"))
            memory = ContextMemory(directory, bus=bus)
            # Only completed ordinary replies belong in this session's cognitive history.
            bus.off(Event.SPEECH_RECOGNIZED, memory._on_speech)
            bus.off(Event.SPEAKING_STARTED, memory._on_speaking)

            def speak(message):
                if state.state == "IDLE":
                    bus.emit(Event.PROCESSING_STARTED, {"text": "Preparing approval response"})
                try:
                    tell(message)
                    if tts is not None and not cancel.is_set():
                        tts(message, cancel, lambda: bus.emit(Event.SPEAKING_STARTED))
                except InterruptedError:
                    cancel.set()
                except SpeechOutputError as exc:
                    tell(f"Speech output unavailable: {exc} The response is shown above.")
                except Exception as exc:
                    tell(f"Speech output unavailable ({type(exc).__name__}). The response is shown above.")
                finally:
                    if state.state == "SPEAKING":
                        bus.emit(Event.SPEAKING_FINISHED)
                    else:
                        state.set_state("IDLE")

            def clarify(_reason):
                speak("The simulated change to 30 percent volume is still pending. Say 'yes, proceed' to approve it, "
                      "'no' to deny it, or 'show me' for the read-only details.")

            coordinator = VoiceApprovalCoordinator(DurableApprovalProvider(store, session), speak=speak,
                                                   show_details=show_details, clarify=clarify)
            router = IntentRouter()
            started = False

            def start_proposal():
                nonlocal started
                opened = datetime.now(timezone.utc)
                coordinator.begin(replace(request, created_at=opened, expires_at=opened + timedelta(minutes=2)),
                                  presentation)
                started = True

            def handle_transcript(data):
                if cancel.is_set():
                    return
                text = data["text"]
                decision = coordinator._interpret(text, presentation)
                if data["request_id"] is not None:
                    if (decision == ApprovalDecisionType.APPROVE and coordinator._normalize(text) != "yes proceed"
                            and data["request_id"] == coordinator.active_request_id):
                        clarify("")
                        return
                    coordinator.handle_recognition(**data)
                    return
                if reply is not None and decision in {ApprovalDecisionType.APPROVE, ApprovalDecisionType.DENY,
                                                      ApprovalDecisionType.REQUEST_DETAILS}:
                    speak("There is no pending preview proposal.")
                    return
                intent = router.route(text)
                if intent == {"tool": "system_control", "params": {"action": "volume_set", "value": "30"}}:
                    if started:
                        speak("The demonstration proposal is already closed. You can exit with Q.")
                    else:
                        start_proposal()
                elif intent:
                    speak("This preview supports one simulated volume proposal. Try 'set volume to 30'.")
                elif reply is not None:
                    try:
                        answer = reply_with_context(memory, text, reply, cancel)
                    except InterruptedError:
                        cancel.set()
                        return
                    except ReplyUnavailable as exc:
                        if not cancel.is_set():
                            speak(str(exc))
                        return
                    except Exception:
                        if not cancel.is_set():
                            speak("The conversation backend is unavailable. You can try another turn.")
                        return
                    if not cancel.is_set():
                        speak(answer)
                else:
                    speak("Ready for a demo request. Say 'set volume to 30' to preview an approval.")

            transcript_subscription = bus.on(Event.SPEECH_RECOGNIZED, handle_transcript)
            try:
                if conversation:
                    tell("Conversation preview. Type 'set volume to 30' for a simulated proposal. Use /cancel or Q.")
                    if speech is not None:
                        tell("Use /speech <WAV path> for an already recorded command, or type a reply.")
                    if capture is not None:
                        tell("Press Enter to open the microphone, wait for SPEAK, then press Enter to submit. Esc discards the recording.")
                else:
                    tell("Approval preview. Type a transcript such as 'show me', 'yes, proceed', or 'no'. Q exits.")
                    start_proposal()
                while conversation or coordinator.active_request_id:
                    if coordinator.expire_due() and not conversation:
                        break
                    active = coordinator.active_request
                    bus.emit(Event.LISTENING_STARTED)
                    try:
                        turn = read_turn(read, "Transcript> ")
                        live_input = False
                        recognize = speech
                        if isinstance(turn, str):
                            if turn.casefold() == "q":
                                break
                            if turn.casefold() == "/cancel":
                                coordinator.cancel_active()
                                tell("Turn cancelled. You can keep typing.")
                                continue
                        if cancel.is_set():
                            tell("Turn cancelled. You can keep typing.")
                            continue
                        if isinstance(turn, str) and capture is not None and turn.casefold() in ("", "/talk"):
                            # A pending approval uses only the existing local speech or typed path.
                            recognize = (microphone_speech or speech) if active is None else speech
                            if recognize is None:
                                if active is not None:
                                    tell("Approval stays local. Type your decision or 'show me'.")
                                else:
                                    tell("Microphone recognition is unavailable. Type your reply to continue.")
                                continue
                            turn = capture(cancel)
                            live_input = True
                            if cancel.is_set():
                                raise InterruptedError
                        bus.emit(Event.PROCESSING_STARTED, {"text": "Checking conversation turn"})
                        if isinstance(turn, SpeechTurn):
                            try:
                                result = recognize(turn, cancel) if recognize is not None else None
                                if recognize is not None and not isinstance(result, SpeechResult):
                                    raise ValueError("Invalid speech provider result")
                            except InterruptedError:
                                tell("Turn cancelled. You can keep typing.")
                                continue
                            except SpeechUnavailable as exc:
                                tell(f"{exc} Type your reply to continue.")
                                continue
                            except Exception:
                                if cancel.is_set():
                                    tell("Turn cancelled. You can keep typing.")
                                else:
                                    tell("Speech provider failed. Type your reply to continue.")
                                continue
                            if cancel.is_set() or (result and result.status == "cancelled"):
                                tell("Turn cancelled. You can keep typing.")
                                continue
                            if result is None or result.status != "ok" or not result.text.strip():
                                if result and result.status == "failed":
                                    tell("Speech recognition failed. Type your reply to continue.")
                                else:
                                    tell("Speech recognition unavailable. Type your reply to continue.")
                                continue
                            turn = result.text.strip()
                            if live_input:
                                tell(f"Heard: {turn[:2000]}")
                        if turn:
                            bus.emit(Event.SPEECH_RECOGNIZED, {"text": turn[:2000],
                                                               "request_id": active.request_id if active else None,
                                                               "interaction_ref": active.interaction_ref if active else None})
                        if cancel.is_set():
                            tell("Turn cancelled. You can keep typing.")
                    except EOFError:
                        break
                    except InterruptedError:
                        tell("Turn cancelled. You can keep typing.")
                    except KeyboardInterrupt:
                        cancel.set()
                        tell("Turn cancelled. Type Q to leave the preview.")
                    except SpeechUnavailable as exc:
                        tell(f"{exc} Type your reply to continue.")
                    except (OSError, ValueError, wave.Error):
                        tell("Speech input could not be read. Type your reply to continue.")
                    finally:
                        cancel.clear()
                        state.set_state("IDLE")
            finally:
                coordinator.cancel_all()
                state.set_state("IDLE")
                bus.off(transcript_subscription)
                bus.off(presence_subscription)
                bus.clear()
            recorded = store.get_approval_request(request.request_id)
            state = recorded.state if recorded else "NO_PROPOSAL"
            tell(f"Preview result {state}")
            return state
        finally:
            store.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conversation", action="store_true", help="start with a typed request before approval")
    parser.add_argument("--local-stt", action="store_true", help="try admitted local STT for explicit audio turns")
    parser.add_argument("--push-to-talk", action="store_true", help="press Enter to record one bounded microphone turn")
    parser.add_argument("--microphone", type=int, metavar="DEVICE", help="PortAudio microphone index (default: Windows input)")
    parser.add_argument("--allow-groq-audio", action="store_true",
                        help="authorize Groq transcription of completed ordinary push-to-talk clips")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--offline-tts", action="store_true", help="use the existing Windows offline speech engine")
    output.add_argument("--speak", action="store_true", help="prefer admitted Kokoro Isabella, otherwise use Windows TTS")
    parser.add_argument("--allow-groq-text", action="store_true",
                        help="authorize sending ordinary conversation text and recent replies to the configured Groq model")
    args = parser.parse_args(argv)
    if args.allow_groq_text and not args.conversation:
        parser.error("--allow-groq-text requires --conversation")
    if args.push_to_talk and not args.conversation:
        parser.error("--push-to-talk requires --conversation")
    if (args.allow_groq_audio or args.microphone is not None) and not args.push_to_talk:
        parser.error("--allow-groq-audio and --microphone require --push-to-talk")
    if args.microphone is not None and args.microphone < 0:
        parser.error("microphone index must be nonnegative")
    if args.local_stt:
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    reply = None
    if args.allow_groq_text:
        model, reply = configured_groq_reply()
        print(f"Groq text replies enabled for {model}. Ordinary typed text or speech transcripts, plus up to three "
              "preceding ordinary exchanges, are sent to Groq. Device context and approval turns stay local.")
    local = local_speech if args.local_stt else None
    microphone_speech = None
    if args.allow_groq_audio:
        try:
            model, microphone_speech = configured_groq_microphone_speech(local)
            print(f"Groq microphone transcription enabled for {model}. Each submitted ordinary turn may send up to "
                  "12 seconds of mono 16 kHz PCM16 WAV, including the lead-in and any background sound. "
                  "Approval audio and WAV files supplied with /speech stay local.")
        except SpeechUnavailable as exc:
            print(f"{exc} Local input and typing remain available.")
    capture = partial(record_microphone, device=args.microphone,
                      tell=lambda message: print(message, flush=True)) if args.push_to_talk else None
    output_tts = preferred_tts(windows_only=args.offline_tts) if args.speak or args.offline_tts else None
    preview(conversation=args.conversation, speech=local, tts=output_tts, reply=reply,
            capture=capture, microphone_speech=microphone_speech)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ReplyUnavailable as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None
