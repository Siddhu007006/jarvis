from __future__ import annotations

import threading
import time
import unittest

from core.runtime import (
    DependencyError,
    RegistrationError,
    RuntimeManager,
    RuntimeState,
    ServiceSpec,
    ServiceState,
    StartupError,
)


class FakeService:
    def __init__(self, name: str, *, fail_start: bool = False, start_delay: float = 0.0,
                 stop_delay: float = 0.0, join_result: bool = True) -> None:
        self.name = name
        self.fail_start = fail_start
        self.start_delay = start_delay
        self.stop_delay = stop_delay
        self.join_result = join_result
        self.started = False
        self.stop_requested = False
        self.joined = False
        self.events: list[str] = []
        self._workers_stopped = threading.Event()

    def start(self, stop_event: threading.Event) -> None:
        self.events.append("start")
        if self.start_delay:
            deadline = time.monotonic() + self.start_delay
            while time.monotonic() < deadline:
                if stop_event.wait(0.005):
                    return
        if self.fail_start:
            raise ValueError(f"{self.name} start failed")
        self.started = True
        self._workers_stopped.clear()

    def request_stop(self) -> None:
        self.events.append("request_stop")
        self.stop_requested = True
        if self.stop_delay:
            time.sleep(self.stop_delay)
        if self.join_result:
            self._workers_stopped.set()

    def join(self, timeout_s: float) -> bool:
        self.events.append("join")
        self.joined = self._workers_stopped.wait(timeout_s)
        return self.joined

    def health(self) -> dict[str, object]:
        return {"started": self.started, "stop_requested": self.stop_requested}


class RuntimeManagerTests(unittest.TestCase):
    def make_spec(self, service: FakeService, **kwargs: object) -> ServiceSpec:
        return ServiceSpec(name=service.name, service=service, **kwargs)

    def test_topological_start_and_reverse_shutdown_order(self) -> None:
        events: list[str] = []

        class OrderedFake(FakeService):
            def start(self, stop_event: threading.Event) -> None:
                events.append(f"start:{self.name}")
                super().start(stop_event)

            def request_stop(self) -> None:
                events.append(f"stop:{self.name}")
                super().request_stop()

        root = OrderedFake("root")
        child = OrderedFake("child")
        leaf = OrderedFake("leaf")
        manager = RuntimeManager()
        manager.register(self.make_spec(leaf, dependencies=("child",)))
        manager.register(self.make_spec(root))
        manager.register(self.make_spec(child, dependencies=("root",)))

        manager.start_all()
        self.assertEqual(events[:3], ["start:root", "start:child", "start:leaf"])
        self.assertEqual(manager.state, RuntimeState.RUNNING)
        manager.stop_all()
        self.assertEqual(events[3:], ["stop:leaf", "stop:child", "stop:root"])
        self.assertEqual(manager.state, RuntimeState.STOPPED)

    def test_required_start_failure_rolls_back_started_services(self) -> None:
        first = FakeService("first")
        failing = FakeService("failing", fail_start=True)
        manager = RuntimeManager()
        manager.register(self.make_spec(first))
        manager.register(self.make_spec(failing, dependencies=("first",)))

        with self.assertRaises(StartupError) as caught:
            manager.start_all()

        self.assertEqual(caught.exception.service_name, "failing")
        self.assertTrue(first.stop_requested)
        self.assertTrue(first.joined)
        self.assertEqual(manager.state, RuntimeState.FAILED)
        self.assertEqual(manager.snapshot()["services"]["first"]["state"], ServiceState.STOPPED.value)

    def test_optional_start_failure_does_not_fail_runtime(self) -> None:
        healthy = FakeService("healthy")
        optional = FakeService("optional", fail_start=True)
        manager = RuntimeManager()
        manager.register(self.make_spec(healthy))
        manager.register(self.make_spec(optional, optional=True))

        state = manager.start_all()
        self.assertEqual(state["state"], RuntimeState.RUNNING.value)
        self.assertEqual(state["services"]["optional"]["startup_error"], "service 'optional' raised during start: optional start failed")
        manager.stop_all()
        self.assertTrue(healthy.joined)

    def test_duplicate_start_and_stop_are_idempotent(self) -> None:
        service = FakeService("one")
        manager = RuntimeManager()
        manager.register(self.make_spec(service))

        manager.start_all()
        manager.start_all()
        self.assertEqual(service.events.count("start"), 1)
        manager.stop_all()
        manager.stop_all()
        self.assertEqual(service.events.count("request_stop"), 1)

    def test_missing_dependency_is_rejected_before_start(self) -> None:
        service = FakeService("child")
        manager = RuntimeManager()
        manager.register(self.make_spec(service, dependencies=("missing",)))
        with self.assertRaises(DependencyError):
            manager.validate()
        self.assertEqual(service.events, [])

    def test_dependency_cycle_is_rejected_before_start(self) -> None:
        a = FakeService("a")
        b = FakeService("b")
        manager = RuntimeManager()
        manager.register(self.make_spec(a, dependencies=("b",)))
        manager.register(self.make_spec(b, dependencies=("a",)))
        with self.assertRaises(DependencyError):
            manager.start_all()
        self.assertEqual(manager.state, RuntimeState.NEW)
        self.assertEqual(a.events, [])
        self.assertEqual(b.events, [])

    def test_duplicate_registration_is_rejected(self) -> None:
        service = FakeService("same")
        manager = RuntimeManager()
        manager.register(self.make_spec(service))
        with self.assertRaises(RegistrationError):
            manager.register(self.make_spec(FakeService("same")))

    def test_start_timeout_is_reported_and_callback_remains_tracked(self) -> None:
        service = FakeService("slow", start_delay=0.25)
        manager = RuntimeManager()
        manager.register(self.make_spec(service, start_timeout_s=0.03, stop_timeout_s=0.4))

        with self.assertRaises(StartupError):
            manager.start_all()
        snapshot = manager.snapshot()["services"]["slow"]
        self.assertTrue(snapshot["start_timed_out"])
        # The controlled fake observes cancellation and exits rather than being killed.
        self.assertFalse(snapshot["start_callback_alive"])

    def test_stop_timeout_is_reported(self) -> None:
        service = FakeService("stuck", join_result=False)
        manager = RuntimeManager()
        manager.register(self.make_spec(service, stop_timeout_s=0.04))
        manager.start_all()

        snapshot = manager.stop_all()
        self.assertEqual(snapshot["state"], RuntimeState.FAILED.value)
        self.assertEqual(snapshot["services"]["stuck"]["state"], ServiceState.FAILED.value)
        self.assertTrue(snapshot["services"]["stuck"]["stop_timed_out"])

    def test_failed_dependency_prevents_dependent_start(self) -> None:
        dependency = FakeService("dependency", fail_start=True)
        dependent = FakeService("dependent")
        manager = RuntimeManager()
        manager.register(self.make_spec(dependency, optional=True))
        manager.register(self.make_spec(dependent, dependencies=("dependency",)))

        with self.assertRaises(StartupError):
            manager.start_all()
        self.assertEqual(dependent.events, [])

    def test_non_restartable_service_cannot_be_started_again_after_stop(self) -> None:
        service = FakeService("one")
        manager = RuntimeManager()
        manager.register(self.make_spec(service, restartable=False))
        manager.start_all()
        manager.stop_all()
        with self.assertRaises(RuntimeError):
            manager.start_all()
        self.assertEqual(service.events.count("start"), 1)
        self.assertEqual(service.events.count("request_stop"), 1)
        self.assertEqual(manager.state, RuntimeState.STOPPED)

    def test_restartable_service_can_restart_after_confirmed_stop(self) -> None:
        service = FakeService("reusable")
        manager = RuntimeManager()
        manager.register(self.make_spec(service, restartable=True))
        manager.start_all()
        manager.stop_all()
        manager.start_all()
        self.assertEqual(service.events.count("start"), 2)
        self.assertEqual(manager.snapshot()["services"]["reusable"]["restart_count"], 1)
        manager.stop_all()

    def test_timed_out_workers_block_restart_even_when_restartable(self) -> None:
        service = FakeService("stuck", join_result=False)
        manager = RuntimeManager()
        manager.register(self.make_spec(service, restartable=True, stop_timeout_s=0.03))
        manager.start_all()
        manager.stop_all()
        with self.assertRaises(RuntimeError):
            manager.start_all()
        self.assertEqual(service.events.count("start"), 1)

    def test_unregistered_service_contract_is_rejected(self) -> None:
        class BadService:
            pass

        manager = RuntimeManager()
        with self.assertRaises(RegistrationError):
            manager.register(ServiceSpec(name="bad", service=BadService()))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main(verbosity=2)
