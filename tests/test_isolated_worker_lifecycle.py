"""Focused lifecycle races and real venv transport checks."""

import ctypes
import os
import threading
import time
import unittest
from unittest.mock import patch

from core.isolated_worker import containment as native
from core.isolated_worker import lifecycle as life
from core.isolated_worker import protocol as wire


class GatedNative(native.Native):
    def __init__(self, stage):
        super().__init__()
        self.stage = stage
        self.entered = threading.Event()
        self.release = threading.Event()
        self.resume_calls = 0
        self.retained_root = None

    def raw(self, name, *args):
        if name == "CreateProcessW" and self.stage in ("CreateProcessW", "ResumeThread"):
            result = super().raw(name, *args)
            if result[0]:
                info = ctypes.cast(args[-1], ctypes.POINTER(native.ProcessInfo)).contents
                self.retained_root = native.Process.open(self, info.pid)
            if self.stage == name:
                self._block()
            return result
        if name == "ResumeThread":
            self.resume_calls += 1
        if name == self.stage:
            self._block()
        return super().raw(name, *args)

    def _block(self):
        self.entered.set()
        if not self.release.wait(8):
            raise TimeoutError("test did not release native call")


def capture(call, outcomes):
    try:
        outcomes.append(call())
    except Exception as exc:
        outcomes.append(exc)


@unittest.skipUnless(os.name == "nt", "requires native Windows process APIs")
class LifecycleTests(unittest.TestCase):
    def test_real_handshake_request_ping_and_repeated_stop(self):
        worker = life.IsolatedWorker()
        self.addCleanup(worker.stop)
        worker.start()
        self.assertEqual(worker.request("echo\nwith framing"), "echo\nwith framing")
        worker.ping()
        self.assertTrue(worker.stop(), worker.snapshot())
        self.assertTrue(worker.stop())
        self.assertEqual(worker.snapshot()["stop_mode"], "graceful")
        self.assertEqual(worker.snapshot()["io_threads_alive"], 0)
        with self.assertRaises(life.Unavailable):
            worker.start()

    def test_stop_racing_startup_prevents_resume(self):
        api = GatedNative("IsProcessInJob")
        worker = life.IsolatedWorker(_api=api)
        outcomes, stops = [], []
        start = threading.Thread(target=capture, args=(worker.start, outcomes))
        stop = threading.Thread(target=capture, args=(worker.stop, stops))
        start.start()
        try:
            self.assertTrue(api.entered.wait(3))
            stop.start()
            self.assertTrue(worker._guard.cancelled.wait(3))
            api.release.set()
            start.join(5)
            stop.join(5)
            self.assertEqual(len(outcomes), 1)
            self.assertIsInstance(outcomes[0], life.Unavailable)
            self.assertEqual(stops, [True], worker.snapshot())
            self.assertEqual(api.resume_calls, 0)
            self.assertIs(worker.state, life.State.STOPPED)
        finally:
            api.release.set()
            worker.stop()
            start.join(5)
            if stop.ident is not None:
                stop.join(5)

    def test_delayed_native_return_after_start_timeout_cannot_resume(self):
        api = GatedNative("IsProcessInJob")
        worker = life.IsolatedWorker(_api=api)
        outcomes = []
        thread = threading.Thread(target=capture, args=(worker.start, outcomes))
        try:
            with patch.object(life, "STARTUP_S", 0.75):
                thread.start()
                self.assertTrue(api.entered.wait(3))
                thread.join(3)
                self.assertEqual(len(outcomes), 1)
                self.assertIsInstance(outcomes[0], TimeoutError)
                self.assertIs(worker.state, life.State.FAILED)
            api.release.set()
            self.assertTrue(worker.join(5), worker.snapshot())
            self.assertEqual(api.resume_calls, 0)
        finally:
            api.release.set()
            thread.join(5)
            worker.stop()

    def test_active_request_cancellation_is_delivered_once(self):
        worker = life.IsolatedWorker(_fixture=("--fixture", "late"))
        outcomes = []
        thread = threading.Thread(target=capture, args=(lambda: worker.request("cancel me"), outcomes))
        try:
            worker.start()
            thread.start()
            with worker._cv:
                self.assertTrue(worker._cv.wait_for(lambda: b"request-received" in worker._diagnostics, 3))
            self.assertTrue(worker.stop(), worker.snapshot())
            thread.join(3)
            self.assertEqual(len(outcomes), 1)
            self.assertIsInstance(outcomes[0], life.Unavailable)
            self.assertTrue(worker.stop())
        finally:
            worker.stop()
            if thread.ident is not None:
                thread.join(5)

    def test_late_create_return_reaps_new_handles_without_resume(self):
        self._check_native_timeout("CreateProcessW")

    def test_outstanding_resume_is_contained_when_cancelled(self):
        self._check_native_timeout("ResumeThread")

    def _check_native_timeout(self, stage):
        api = GatedNative(stage)
        worker = life.IsolatedWorker(_api=api)
        outcomes = []
        thread = threading.Thread(target=capture, args=(worker.start, outcomes))
        try:
            with patch.object(life, "STARTUP_S", 1):
                thread.start()
                self.assertTrue(api.entered.wait(3))
                self.assertIsNotNone(api.retained_root)
                self.assertFalse(api.retained_root.ended())
                thread.join(3)
                self.assertEqual(len(outcomes), 1)
                self.assertIsInstance(outcomes[0], TimeoutError)
                self.assertIs(worker.state, life.State.FAILED)
                if stage == "ResumeThread":
                    self.assertTrue(api.retained_root.ended(time.monotonic() + 1),
                                    "job must close while resume is still held")
            api.release.set()
            self.assertTrue(worker.join(5), worker.snapshot())
            self.assertTrue(api.retained_root.ended())
            self.assertEqual(api.resume_calls, int(stage == "ResumeThread"))
            self.assertIs(worker.state, life.State.FAILED)
        finally:
            api.release.set()
            thread.join(5)
            worker.stop()
            if api.retained_root is not None:
                api.retained_root.handle.close()
                api.retained_root = None

    def test_ack_without_process_exit_forces_cleanup(self):
        worker = life.IsolatedWorker(_fixture=("--fixture", "ack-hang"))
        try:
            worker.start()
            with patch.object(life, "GRACE_S", 0.5):
                self.assertTrue(worker.stop(), worker.snapshot())
            self.assertTrue(worker._ack)
            self.assertEqual(worker.snapshot()["stop_mode"], "forced")
        finally:
            worker.stop()

    def test_request_timeout_cannot_be_completed_by_a_later_response(self):
        worker = life.IsolatedWorker(_fixture=("--fixture", "late"))
        try:
            worker.start()
            with patch.object(life, "REQUEST_S", 0.3):
                with self.assertRaises(TimeoutError):
                    worker.request("late")
            worker._receive(wire.Frame(wire.Kind.RESULT, 1, worker._instance, {"text": "late"}))
            self.assertIs(worker.state, life.State.FAILED)
            with self.assertRaises(life.Unavailable):
                worker.request("cannot use failed instance")
            self.assertTrue(worker.join(5), worker.snapshot())
        finally:
            worker.stop()
