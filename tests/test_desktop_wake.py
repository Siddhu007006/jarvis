from contextlib import contextmanager, nullcontext
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.desktop_wake import DesktopWake
from core.events import Event as BusEvent, EventBus
from core.resource_manager import ResourceManager


class DesktopWakeTests(unittest.TestCase):
    def test_startup_reservation_survives_stop_until_blocked_model_returns(self):
        entered, finish = Event(), Event()
        manager = ResourceManager()

        def model(**_kwargs):
            entered.set()
            self.assertTrue(finish.wait(3))
            return object()

        service = DesktopWake(EventBus(), Lock(), lambda: True, Mock(), resource_manager=manager)
        with patch.dict(sys.modules, vosk=SimpleNamespace(Model=model)), \
             patch("core.desktop_wake.local_wake_model", return_value=Path("test-model")):
            service.start(Event())
            try:
                service.set_enabled(True)
                self.assertTrue(entered.wait(2))
                self.assertTrue(manager.wake_start_pending)
                service.request_stop()
                self.assertFalse(service.join(.02))
                self.assertTrue(manager.wake_start_pending)
            finally:
                finish.set()
                service.request_stop()
                self.assertTrue(service.join(2))
            self.assertFalse(manager.wake_start_pending)

    def test_failed_model_initialization_releases_startup_reservation(self):
        failed = Event()
        manager = ResourceManager()
        service = DesktopWake(EventBus(), Lock(), lambda: True, lambda _reason: failed.set(),
                              resource_manager=manager)
        with patch("core.desktop_wake.local_wake_model", return_value=None):
            service.start(Event())
            try:
                service.set_enabled(True)
                self.assertTrue(failed.wait(2))
                self.assertFalse(manager.wake_start_pending)
            finally:
                service.request_stop()
                self.assertTrue(service.join(2))

    def test_wake_overflow_discards_backlog_before_decoding_fresh_audio(self):
        service = DesktopWake(EventBus(), Lock(), lambda: True, Mock())
        service._stop = Event()
        service.set_enabled(True)
        queue = Queue(maxsize=4)
        owner = Mock(wraps=queue, maxsize=queue.maxsize)

        def after_drain():
            try:
                return queue.get_nowait()
            except Empty:
                queue.put_nowait(b"fresh")
                raise

        owner.get_nowait.side_effect = after_drain

        @contextmanager
        def stream(callback, **_options):
            for _ in range(5):
                callback(b"old", 1, None, None)
            yield

        audio = SimpleNamespace(RawInputStream=stream, query_devices=lambda *a, **kw: {"name": "mic"},
                                check_input_settings=Mock())
        recognizer = Mock()
        recognizer.AcceptWaveform.return_value = False
        recognizer.PartialResult.return_value = '{"partial":"jarvis"}'
        with patch.dict(sys.modules, sounddevice=audio), patch("core.desktop_wake.Queue", return_value=owner), \
                patch("core.desktop_wake.keyword_recognizer", return_value=recognizer):
            self.assertTrue(service._listen())
        recognizer.Reset.assert_called_once_with()
        recognizer.AcceptWaveform.assert_called_once_with(b"fresh")


    def test_wake_worker_can_stop_while_conversation_owns_microphone(self):
        mic = Mock(wraps=Lock())
        mic.acquire()
        service = DesktopWake(EventBus(), mic, lambda: True, Mock())
        try:
            with patch("core.desktop_wake.local_wake_model") as find:
                service.start(Event())
                service.set_enabled(True)
                self.assertFalse(service._stop.wait(.10))
                service.request_stop()
                self.assertTrue(service.join(1.))
                find.assert_not_called()
        finally:
            service.request_stop()
            service.join(1.)
            mic.release()

    def test_open_stream_without_frames_is_not_ready(self):
        mic, bus, report, readiness = Lock(), EventBus(), Mock(), Mock()
        service = DesktopWake(bus, mic, lambda: True, report, readiness)
        service._stop = Event()
        service.set_enabled(True)
        audio = SimpleNamespace(RawInputStream=lambda **kwargs: nullcontext(),
                                query_devices=lambda *a, **kw: {"name": "mic"},
                                check_input_settings=Mock())
        with patch.dict(sys.modules, sounddevice=audio), \
                patch("core.desktop_wake.keyword_recognizer"), \
                patch("core.desktop_wake.monotonic", side_effect=(0., 5.)):
            with self.assertRaisesRegex(TimeoutError, "No microphone frames"):
                service._listen()
        readiness.assert_not_called()

    def test_wake_is_opt_in_and_releases_the_mic_before_dispatch(self):
        observed = Event()
        mic = Lock()
        bus = EventBus()
        model = Mock(return_value=object())
        opened, closed, events = [], [], []

        @contextmanager
        def stream(**kwargs):
            self.assertTrue(mic.locked())
            opened.append(True)
            kwargs["callback"](b"\0\0", 1, None, None)
            try:
                yield
            finally:
                closed.append(True)

        service = DesktopWake(bus, mic, lambda: True, Mock())

        def activated(payload):
            events.append((payload["phrase"], mic.locked(), len(closed)))
            service.set_enabled(False)
            observed.set()

        bus.on(BusEvent.WAKE_WORD_DETECTED, activated)
        modules = {
            "vosk": SimpleNamespace(Model=model),
            "sounddevice": SimpleNamespace(
                RawInputStream=stream, query_devices=lambda *_args, **_kwargs: {"name": "test mic"},
                check_input_settings=lambda **_kwargs: None,
            ),
        }
        rec = SimpleNamespace(AcceptWaveform=lambda _: False, PartialResult=lambda: '{"partial":"hey jarvis"}')
        with patch.dict(sys.modules, modules), patch("core.desktop_wake.local_wake_model", return_value=Path("test-model")), \
             patch("core.desktop_wake.keyword_recognizer", return_value=rec):
            service.start(Event())
            try:
                self.assertFalse(observed.wait(.05))
                self.assertEqual(opened, [])
                model.assert_not_called()
                service.set_enabled(True)
                self.assertTrue(observed.wait(2))
            finally:
                service.request_stop()
                self.assertTrue(service.join(2))
        self.assertEqual(events, [("jarvis", False, 1)])
        model.assert_called_once_with(model_path="test-model")
