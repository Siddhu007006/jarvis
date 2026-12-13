"""Exercise the opt-in preview with injected terminal transcripts."""

from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from benchmarks.conversation_preview_io import SpeechResult, SpeechTurn, local_speech
from benchmarks.voice_approval_preview import preview
from core import stt
from core.events import EventBus
from core.resource_manager import MemoryPressure, ModelResourceProfile, ResourceManager, ResourceSnapshot


class VoiceApprovalPreviewTests(unittest.TestCase):
    def test_details_then_approval(self):
        messages = []
        phrases = iter(("show me", "yes, proceed"))
        self.assertEqual(preview(read=lambda _: next(phrases), tell=messages.append), "APPROVED")
        self.assertTrue(any("temporary task database" in line for line in messages))
        states = [line for line in messages if line.startswith("[")]
        self.assertEqual(states[:2], ["[PROCESSING]", "[IDLE]"])
        self.assertEqual(states[2:], ["[LISTENING]", "[PROCESSING]", "[IDLE]"] * 2)

    def test_deny_and_exit_close_the_demo_request(self):
        for phrase, state in (("no", "DENIED"), ("q", "CANCELLED")):
            with self.subTest(phrase=phrase):
                self.assertEqual(preview(read=lambda _: phrase, tell=lambda _: None), state)

    def test_conversation_routes_to_demo_only_and_returns_to_conversation(self):
        messages = []
        phrases = iter(("yes, proceed", "shutdown", "set volume to 30", "show me", "yes, proceed", "hi", "q"))
        self.assertEqual(preview(read=lambda _: next(phrases), tell=messages.append, conversation=True), "APPROVED")
        self.assertEqual(sum("Approval request for" in line for line in messages), 1)
        self.assertEqual(sum("recorded approval" in line for line in messages), 1)
        self.assertEqual(sum("Ready for a demo request" in line for line in messages), 2)
        self.assertTrue(any("supports one simulated" in line for line in messages))

    def test_typed_and_injected_speech_share_history_and_tts(self):
        cancel = Event()
        speech = Mock(return_value=SpeechResult("second question", "ok"))
        reply = Mock(side_effect=("first reply", "second reply"))
        tts = Mock(side_effect=lambda _message, _cancel, started: started())
        messages = []
        audio = SpeechTurn(b"\0\0")
        turns = iter(("first question", audio, "q"))
        self.assertEqual(preview(read=lambda _: next(turns), tell=messages.append, conversation=True,
                                 speech=speech, reply=reply, tts=tts, cancel_event=cancel), "NO_PROPOSAL")
        speech.assert_called_once_with(audio, cancel)
        history = reply.call_args.args[0]
        self.assertEqual([(m["role"], m["parts"][0]["text"]) for m in history],
                         [("user", "first question"), ("assistant", "first reply"), ("user", "second question")])
        self.assertEqual([call.args[0] for call in tts.call_args_list], ["first reply", "second reply"])
        self.assertEqual([m for m in messages if m.startswith("[")][:8],
                         ["[LISTENING]", "[PROCESSING]", "[SPEAKING]", "[IDLE]"] * 2)

    def test_missing_or_failed_speech_falls_back_to_text_in_the_same_approval(self):
        for speech in (None, Mock(return_value=SpeechResult()), Mock(side_effect=RuntimeError("private failure"))):
            with self.subTest(speech=speech):
                messages = []
                turns = iter(("set volume to 30", SpeechTurn(b"\0\0"), "yes, proceed", "q"))
                result = preview(read=lambda _: next(turns), tell=messages.append, conversation=True, speech=speech)
                self.assertEqual(result, "APPROVED")
                self.assertTrue(any("Type your reply to continue" in line for line in messages))
                self.assertFalse(any("private failure" in line for line in messages))

    def test_cancelled_late_speech_cannot_approve_and_text_still_works(self):
        def cancel_before_result(_audio, event):
            event.set()
            return SpeechResult("yes, proceed", "ok")

        for speech in (cancel_before_result, Mock(side_effect=InterruptedError)):
            with self.subTest(speech=speech):
                messages = []
                turns = iter(("set volume to 30", SpeechTurn(b"\0\0"), "no", "q"))
                result = preview(read=lambda _: next(turns), tell=messages.append, conversation=True, speech=speech)
                self.assertEqual(result, "DENIED")
                self.assertTrue(any("Turn cancelled" in line for line in messages))

    def test_backend_and_tts_failures_keep_response_loop_and_cleanup(self):
        bus = EventBus()
        messages = []
        turns = iter(("first message", "second message", "third message", "q"))
        reply = Mock(side_effect=(RuntimeError("private reply failure"), "second answer", "third answer"))
        tts = Mock(side_effect=RuntimeError("private tts failure"))
        with tempfile.TemporaryDirectory() as root, patch("benchmarks.voice_approval_preview.EventBus", return_value=bus), \
                patch("benchmarks.voice_approval_preview.TemporaryDirectory",
                      side_effect=lambda **kwargs: tempfile.TemporaryDirectory(dir=root, **kwargs)):
            result = preview(read=lambda _: next(turns), tell=messages.append, conversation=True, reply=reply, tts=tts)
            self.assertEqual(list(Path(root).iterdir()), [])
        self.assertEqual(result, "NO_PROPOSAL")
        self.assertIn("third answer", messages)
        self.assertTrue(any("conversation backend is unavailable" in line for line in messages))
        self.assertTrue(any("Speech output unavailable" in line for line in messages))
        self.assertNotIn("[SPEAKING]", messages)
        self.assertNotIn("first message", str(reply.call_args.args[0]))
        self.assertEqual(bus._subscriptions, {})

    def test_explicit_cancel_closes_proposal_and_returns_to_conversation(self):
        messages = []
        turns = iter(("set volume to 30", "/cancel", "hello", "q"))
        self.assertEqual(preview(read=lambda _: next(turns), tell=messages.append, conversation=True), "CANCELLED")
        self.assertTrue(any("Ready for a demo request" in line for line in messages))

    def test_wav_input_is_bounded_and_a_bad_header_falls_back_to_text(self):
        with tempfile.TemporaryDirectory() as directory:
            good = Path(directory) / "command clip.wav"
            bad = Path(directory) / "bad.wav"
            bad.write_bytes(b"RIFF")
            pcm = b"\x08\x00" * 800
            with wave.open(str(good), "wb") as audio:
                audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                audio.writeframes(pcm)
            turns = iter((f'/speech "{bad}"', f'/speech "{good}"', "q"))
            messages = []
            speech = Mock(return_value=SpeechResult("hello", "ok"))
            preview(read=lambda _: next(turns), tell=messages.append, conversation=True, speech=speech)
            self.assertEqual(speech.call_args.args[0].pcm, pcm)
            speech.assert_called_once()
            self.assertTrue(any("Speech input could not be read" in line for line in messages))


class ConversationAdapterTests(unittest.TestCase):
    def test_local_stt_owns_admission_and_never_calls_cloud(self):
        manager = ResourceManager()
        manager.register_model_profile(ModelResourceProfile("stt", "faster-whisper:base", 1024, 1024, "fixture"))
        manager.sample = lambda: ResourceSnapshot(900, .1, 0, MemoryPressure.CRITICAL, 1000, 2000, 1000)
        status = stt.get_stt_status()
        self.addCleanup(stt._set_stt_status, stt.STTState(status.pop("state")), **status)
        audio = SpeechTurn(bytes(3200))
        with patch.object(stt, "get_resource_manager", return_value=manager), \
                patch.object(stt, "_configured_whisper_model", return_value="base"), \
                patch.object(stt, "_get_model") as load, patch.object(stt, "_transcribe_cloud_command") as cloud:
            self.assertEqual(local_speech(audio, Event()).status, "unavailable")
            load.assert_not_called()
            self.assertIn("critical", stt.get_stt_status()["reason"])
            manager.sample = lambda: ResourceSnapshot(4096, .5, 0, MemoryPressure.NORMAL, 1000, 100_000, 99_000)
            model = Mock()
            model.transcribe.return_value = ([SimpleNamespace(text="hello", avg_logprob=-.1)],
                                             SimpleNamespace(language="en"))
            load.return_value = model
            with patch.object(stt, "_estimate_beam_size", return_value=1):
                self.assertEqual(local_speech(audio, Event()), SpeechResult("hello", "ok"))
                model.transcribe.side_effect = RuntimeError("controlled inference failure")
                self.assertEqual(local_speech(audio, Event()).status, "failed")
            cloud.assert_not_called()
        self.assertEqual(manager.active_lease_count, 0)

