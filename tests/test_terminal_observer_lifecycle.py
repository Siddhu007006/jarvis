from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

from core.events import EventBus
from core.runtime import RuntimeManager, ServiceSpec
from core.terminal_observer import TerminalObserver


class TerminalObserverLifecycleTests(unittest.TestCase):
    def test_repeated_start_uses_one_worker_and_stop_joins_it(self):
        observer = TerminalObserver()
        checked = threading.Event()
        observer._check = checked.set

        observer.start()
        worker = observer._thread
        observer.start()

        self.assertIs(observer._thread, worker)
        self.assertTrue(checked.wait(1.0))
        self.assertTrue(observer.stop(1.0))
        self.assertFalse(observer.health()["worker_alive"])

    def test_timeout_reports_worker_alive_without_terminating_it(self):
        observer = TerminalObserver()
        entered = threading.Event()
        release = threading.Event()

        def blocked_check():
            entered.set()
            release.wait(1.0)

        observer._check = blocked_check
        observer.start()
        self.assertTrue(entered.wait(1.0))
        self.assertFalse(observer.stop(0.01))
        self.assertTrue(observer.health()["worker_alive"])

        release.set()
        self.assertTrue(observer.join(1.0))
        self.assertFalse(observer.health()["worker_alive"])

    def test_runtime_stops_observer_before_event_bus(self):
        bus = EventBus()
        stopped_while_bus_running = []

        class OrderedObserver(TerminalObserver):
            def request_stop(self):
                stopped_while_bus_running.append(bus.health()["started"])
                super().request_stop()

        observer = OrderedObserver(bus=bus)
        observer._check = lambda: None
        manager = RuntimeManager()
        manager.register(ServiceSpec("event_bus", bus, restartable=True))
        manager.register(ServiceSpec(
            "terminal_observer", observer, dependencies=("event_bus",),
            restartable=True, stop_timeout_s=1.0,
        ))

        manager.start_all()
        snapshot = manager.stop_all()

        self.assertEqual(stopped_while_bus_running, [True])
        self.assertEqual(snapshot["state"], "STOPPED")
        self.assertFalse(observer.health()["worker_alive"])
        self.assertFalse(bus.health()["started"])

    def test_failed_runtime_start_rolls_back_event_bus(self):
        bus = EventBus()
        observer = TerminalObserver(bus=bus)
        with patch.object(observer, "start", side_effect=RuntimeError("start failed")):
            manager = RuntimeManager()
            manager.register(ServiceSpec("event_bus", bus, restartable=True))
            manager.register(ServiceSpec(
                "terminal_observer", observer, dependencies=("event_bus",),
                optional=False, restartable=True,
            ))
            with self.assertRaises(Exception):
                manager.start_all()

        self.assertFalse(bus.health()["started"])
        self.assertEqual(manager.snapshot()["services"]["event_bus"]["state"], "STOPPED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
