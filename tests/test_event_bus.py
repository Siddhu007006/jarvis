from __future__ import annotations

import threading
import time
import unittest

from core.events import EventBus
from core.runtime import RuntimeManager, ServiceSpec, RuntimeState


class EventBusTests(unittest.TestCase):
    def test_sync_dispatch_is_inline_and_isolates_exception(self):
        bus = EventBus()
        seen = []
        bus.on("event", lambda data: seen.append((data, threading.current_thread().name)))
        bus.on("event", lambda _data: (_ for _ in ()).throw(ValueError("bad subscriber")))
        bus.on("event", lambda data: seen.append((data, threading.current_thread().name)))
        caller = threading.current_thread().name
        bus.emit("event", 4)
        self.assertEqual(seen, [(4, caller), (4, caller)])

    def test_async_fifo_order_and_worker_bound(self):
        bus = EventBus(worker_count=1, queue_capacity=8)
        seen = []
        done = threading.Event()
        def callback(data):
            seen.append(data)
            if data == 4:
                done.set()
        bus.on("event", callback)
        bus.start()
        self.assertTrue(bus.start() is None)
        for value in range(5):
            self.assertTrue(bus.emit_async("event", value))
        self.assertTrue(done.wait(1))
        self.assertEqual(seen, list(range(5)))
        self.assertEqual(bus.health()["active_workers"], 1)
        self.assertTrue(bus.stop())
        self.assertEqual(bus.health()["active_workers"], 0)

    def test_queue_saturation_is_bounded_and_observable(self):
        bus = EventBus(worker_count=1, queue_capacity=1, enqueue_timeout_s=0)
        entered = threading.Event()
        release = threading.Event()
        bus.on("block", lambda _data: (entered.set(), release.wait(1)))
        bus.start()
        self.assertTrue(bus.emit_async("block", "worker"))
        self.assertTrue(entered.wait(1))
        self.assertTrue(bus.emit_async("queued", "one"))
        self.assertFalse(bus.emit_async("critical-command", "visible-rejection"))
        health = bus.health()
        self.assertEqual(health["queue_depth"], 1)
        self.assertEqual(health["rejected"], 1)
        release.set()
        self.assertTrue(bus.stop(timeout_s=1))

    def test_subscription_handle_and_duplicate_detection(self):
        bus = EventBus()
        seen = []
        callback = seen.append
        first = bus.on("event", callback)
        second = bus.on("event", callback)
        self.assertEqual(first, second)
        bus.emit("event", 1)
        self.assertEqual(seen, [1])
        bus.off(first)
        bus.emit("event", 2)
        self.assertEqual(seen, [1])

    def test_legacy_unsubscribe_and_clear_do_not_stop_workers(self):
        bus = EventBus()
        seen = []
        callback = seen.append
        bus.on("event", callback)
        bus.off("event", callback)
        bus.on("event", callback)
        bus.start()
        bus.clear()
        self.assertTrue(bus.emit_async("event", 3))
        time.sleep(0.03)
        self.assertEqual(seen, [])
        self.assertTrue(bus.health()["started"])
        self.assertTrue(bus.stop())

    def test_shutdown_drains_pending_events_and_repeats_cleanly(self):
        bus = EventBus(worker_count=2, queue_capacity=16)
        seen = []
        bus.on("event", seen.append)
        for _ in range(3):
            bus.start()
            for value in range(5):
                self.assertTrue(bus.emit_async("event", value, timeout=0.2))
            self.assertTrue(bus.stop(timeout_s=1))
        self.assertEqual(len(seen), 15)
        self.assertEqual(bus.health()["active_workers"], 0)

    def test_stopped_dispatcher_rejects_async_event(self):
        bus = EventBus()
        self.assertFalse(bus.emit_async("event", 1))
        self.assertEqual(bus.health()["rejected"], 1)

    def test_runtime_manager_owns_bus_start_and_stop(self):
        bus = EventBus()
        runtime = RuntimeManager()
        runtime.register(ServiceSpec("event_bus", bus, restartable=True))
        self.assertEqual(runtime.start_all()["state"], RuntimeState.RUNNING.value)
        self.assertTrue(bus.health()["accepting"])
        self.assertEqual(runtime.stop_all()["state"], RuntimeState.STOPPED.value)
        self.assertFalse(bus.health()["started"])

    def test_head_of_line_block_preserves_fifo_and_reports_latency(self):
        bus = EventBus(worker_count=1, queue_capacity=4, enqueue_timeout_s=0)
        entered = threading.Event()
        release = threading.Event()
        seen = []
        def slow(data):
            entered.set()
            release.wait(1)
            seen.append(("slow", data))
        bus.on("slow", slow)
        bus.on("later", lambda data: seen.append(("later", data)))
        bus.start()
        self.assertTrue(bus.emit_async("slow", 1))
        self.assertTrue(entered.wait(1))
        self.assertTrue(bus.emit_async("later", 2))
        time.sleep(0.03)
        self.assertEqual(seen, [])
        release.set()
        deadline = time.monotonic() + 1
        while bus.health()["completed"] < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(seen, [("slow", 1), ("later", 2)])
        health = bus.health()
        self.assertGreater(health["queue_wait_max_s"], 0)
        self.assertGreaterEqual(health["handler_duration_max_s"], 0)
        self.assertTrue(bus.stop())

    def test_handler_exception_does_not_kill_worker(self):
        bus = EventBus(worker_count=1)
        seen = []
        completed = threading.Event()
        bus.on("bad", lambda _data: (_ for _ in ()).throw(ValueError("boom")))
        bus.on("good", lambda data: (seen.append(data), completed.set()))
        bus.start()
        self.assertTrue(bus.emit_async("bad", None))
        self.assertTrue(bus.emit_async("good", 7))
        self.assertTrue(completed.wait(1))
        self.assertEqual(seen, [7])
        self.assertEqual(bus.health()["handler_errors"], 1)
        self.assertEqual(bus.health()["completed"], 2)
        self.assertTrue(bus.stop())

    def test_shutdown_timeout_reports_pending_work_and_worker(self):
        bus = EventBus(worker_count=1, queue_capacity=3, enqueue_timeout_s=0)
        entered = threading.Event()
        release = threading.Event()
        bus.on("slow", lambda _data: (entered.set(), release.wait(1)))
        bus.start()
        self.assertTrue(bus.emit_async("slow", 1))
        self.assertTrue(entered.wait(1))
        self.assertTrue(bus.emit_async("slow", 2))
        self.assertFalse(bus.stop(timeout_s=0.01))
        health = bus.health()
        self.assertEqual(health["pending_after_shutdown_timeout"], 1)
        self.assertEqual(health["active_workers"], 1)
        release.set()
        self.assertTrue(bus.join(timeout_s=1))
        self.assertEqual(bus.health()["active_workers"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
