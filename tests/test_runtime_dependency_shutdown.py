from __future__ import annotations

import threading
import unittest

from core.runtime import RuntimeManager, ServiceSpec, ServiceState, RuntimeState


class ManagedFake:
    def __init__(self, name: str, *, join_result: bool = True,
                 raise_on_stop: bool = False, report_alive_after_join: bool = False):
        self.name = name
        self.join_result = join_result
        self.raise_on_stop = raise_on_stop
        self.report_alive_after_join = report_alive_after_join
        self.alive = False
        self.stop_requests = 0
        self.join_calls = 0

    def start(self, stop_event: threading.Event) -> None:
        self.alive = True

    def request_stop(self) -> None:
        self.stop_requests += 1
        if self.raise_on_stop:
            raise RuntimeError(f"{self.name} stop failed")

    def join(self, timeout_s: float) -> bool:
        self.join_calls += 1
        if not self.join_result:
            return False
        if not self.report_alive_after_join:
            self.alive = False
        return True

    def health(self) -> dict:
        return {"worker_alive": self.alive}


def build_runtime(services: dict[str, ManagedFake], dependencies: dict[str, tuple[str, ...]]):
    runtime = RuntimeManager()
    for name, service in services.items():
        runtime.register(ServiceSpec(
            name=name,
            service=service,
            dependencies=dependencies.get(name, ()),
            restartable=True,
            stop_timeout_s=0.05,
        ))
    runtime.start_all()
    return runtime


class RuntimeDependencyShutdownTests(unittest.TestCase):
    def test_successful_dependent_stop_then_stops_dependency(self):
        bus = ManagedFake("bus")
        observer = ManagedFake("observer")
        runtime = build_runtime(
            {"event_bus": bus, "terminal_observer": observer},
            {"terminal_observer": ("event_bus",)},
        )

        result = runtime.stop_all()

        self.assertEqual(result["state"], RuntimeState.STOPPED.value)
        self.assertEqual(result["services"]["terminal_observer"]["state"], ServiceState.STOPPED.value)
        self.assertEqual(result["services"]["event_bus"]["state"], ServiceState.STOPPED.value)
        self.assertEqual(observer.stop_requests, 1)
        self.assertEqual(bus.stop_requests, 1)

    def test_timeout_keeps_event_bus_running_and_marks_it_blocked(self):
        bus = ManagedFake("bus")
        observer = ManagedFake("observer", join_result=False)
        runtime = build_runtime(
            {"event_bus": bus, "terminal_observer": observer},
            {"terminal_observer": ("event_bus",)},
        )

        result = runtime.stop_all()

        self.assertEqual(result["state"], RuntimeState.FAILED.value)
        self.assertEqual(result["services"]["terminal_observer"]["state"], ServiceState.FAILED.value)
        self.assertTrue(result["services"]["terminal_observer"]["stop_timed_out"])
        self.assertTrue(result["services"]["terminal_observer"]["service_health"]["worker_alive"])
        self.assertEqual(result["services"]["event_bus"]["state"], ServiceState.BLOCKED.value)
        self.assertTrue(result["services"]["event_bus"]["service_health"]["worker_alive"])
        self.assertEqual(result["services"]["event_bus"]["blocked_by"], ["terminal_observer"])
        self.assertEqual(result["shutdown_blocked"], {"event_bus": ["terminal_observer"]})
        self.assertEqual(bus.stop_requests, 0)

    def test_stop_exception_keeps_dependency_running(self):
        bus = ManagedFake("bus")
        observer = ManagedFake("observer", raise_on_stop=True)
        runtime = build_runtime(
            {"event_bus": bus, "terminal_observer": observer},
            {"terminal_observer": ("event_bus",)},
        )

        result = runtime.stop_all()

        self.assertEqual(result["services"]["terminal_observer"]["state"], ServiceState.FAILED.value)
        self.assertEqual(result["services"]["event_bus"]["state"], ServiceState.BLOCKED.value)
        self.assertEqual(result["services"]["event_bus"]["blocked_by"], ["terminal_observer"])
        self.assertTrue(bus.alive)
        self.assertEqual(bus.stop_requests, 0)

    def test_join_success_does_not_override_health_reporting_live_worker(self):
        bus = ManagedFake("bus")
        observer = ManagedFake("observer", report_alive_after_join=True)
        runtime = build_runtime(
            {"event_bus": bus, "terminal_observer": observer},
            {"terminal_observer": ("event_bus",)},
        )

        result = runtime.stop_all()

        self.assertEqual(result["services"]["terminal_observer"]["state"], ServiceState.FAILED.value)
        self.assertIn("reported live workers", result["services"]["terminal_observer"]["last_exception"])
        self.assertEqual(result["services"]["event_bus"]["state"], ServiceState.BLOCKED.value)
        self.assertEqual(bus.stop_requests, 0)

    def test_three_service_chain_retains_transitive_dependencies_but_stops_independent(self):
        service_c = ManagedFake("C")
        service_b = ManagedFake("B")
        service_a = ManagedFake("A", join_result=False)
        independent_d = ManagedFake("D")
        runtime = build_runtime(
            {"C": service_c, "B": service_b, "A": service_a, "D": independent_d},
            {"B": ("C",), "A": ("B",)},
        )

        result = runtime.stop_all()

        self.assertEqual(result["services"]["A"]["state"], ServiceState.FAILED.value)
        self.assertEqual(result["services"]["B"]["state"], ServiceState.BLOCKED.value)
        self.assertEqual(result["services"]["C"]["state"], ServiceState.BLOCKED.value)
        self.assertEqual(result["services"]["B"]["blocked_by"], ["A"])
        self.assertEqual(result["services"]["C"]["blocked_by"], ["B"])
        self.assertEqual(result["services"]["D"]["state"], ServiceState.STOPPED.value)
        self.assertEqual(independent_d.stop_requests, 1)
        self.assertEqual(service_b.stop_requests, 0)
        self.assertEqual(service_c.stop_requests, 0)

    def test_shared_dependency_lists_only_surviving_dependents(self):
        shared = ManagedFake("shared")
        survivor = ManagedFake("survivor", join_result=False)
        stopped = ManagedFake("stopped")
        runtime = build_runtime(
            {"shared": shared, "survivor": survivor, "stopped": stopped},
            {"survivor": ("shared",), "stopped": ("shared",)},
        )

        result = runtime.stop_all()

        self.assertEqual(result["services"]["stopped"]["state"], ServiceState.STOPPED.value)
        self.assertEqual(result["services"]["shared"]["state"], ServiceState.BLOCKED.value)
        self.assertEqual(result["services"]["shared"]["blocked_by"], ["survivor"])
        self.assertEqual(shared.stop_requests, 0)

    def test_retry_stops_failed_service_then_previously_blocked_dependency(self):
        bus = ManagedFake("bus")
        observer = ManagedFake("observer", join_result=False)
        runtime = build_runtime(
            {"event_bus": bus, "terminal_observer": observer},
            {"terminal_observer": ("event_bus",)},
        )

        first = runtime.stop_all()
        self.assertEqual(first["services"]["event_bus"]["state"], ServiceState.BLOCKED.value)
        observer.join_result = True
        second = runtime.stop_all()

        self.assertEqual(second["state"], RuntimeState.STOPPED.value)
        self.assertEqual(second["services"]["terminal_observer"]["state"], ServiceState.STOPPED.value)
        self.assertFalse(second["services"]["terminal_observer"]["stop_timed_out"])
        self.assertEqual(second["services"]["event_bus"]["state"], ServiceState.STOPPED.value)
        self.assertEqual(observer.stop_requests, 2)
        self.assertEqual(bus.stop_requests, 1)

    def test_retry_clears_stop_exception_then_stops_dependency(self):
        bus = ManagedFake("bus")
        observer = ManagedFake("observer", raise_on_stop=True)
        runtime = build_runtime(
            {"event_bus": bus, "terminal_observer": observer},
            {"terminal_observer": ("event_bus",)},
        )
        runtime.stop_all()
        observer.raise_on_stop = False

        result = runtime.stop_all()

        self.assertEqual(result["state"], RuntimeState.STOPPED.value)
        self.assertEqual(bus.stop_requests, 1)

    def test_repeated_shutdown_does_not_repeat_successful_stops(self):
        dependency = ManagedFake("dependency")
        dependent = ManagedFake("dependent")
        runtime = build_runtime(
            {"dependency": dependency, "dependent": dependent},
            {"dependent": ("dependency",)},
        )

        runtime.stop_all()
        runtime.stop_all()

        self.assertEqual(dependent.stop_requests, 1)
        self.assertEqual(dependency.stop_requests, 1)

    def test_independent_service_stops_despite_another_service_failure(self):
        bad = ManagedFake("bad", join_result=False)
        independent = ManagedFake("independent")
        runtime = build_runtime({"bad": bad, "independent": independent}, {})

        result = runtime.stop_all()

        self.assertEqual(result["state"], RuntimeState.FAILED.value)
        self.assertEqual(result["services"]["independent"]["state"], ServiceState.STOPPED.value)
        self.assertEqual(independent.stop_requests, 1)

    def test_startup_rollback_retains_dependency_if_failed_service_cleanup_raises(self):
        dependency = ManagedFake("dependency")

        class FailingStartup(ManagedFake):
            def start(self, stop_event: threading.Event) -> None:
                raise RuntimeError("startup failed")

        failing = FailingStartup("failing", raise_on_stop=True)
        runtime = RuntimeManager()
        runtime.register(ServiceSpec("dependency", dependency, restartable=True))
        runtime.register(ServiceSpec(
            "failing", failing, dependencies=("dependency",), restartable=True,
        ))

        with self.assertRaises(Exception):
            runtime.start_all()

        snapshot = runtime.snapshot()
        self.assertEqual(snapshot["services"]["failing"]["state"], ServiceState.FAILED.value)
        self.assertEqual(snapshot["services"]["dependency"]["state"], ServiceState.BLOCKED.value)
        self.assertEqual(snapshot["services"]["dependency"]["blocked_by"], ["failing"])
        self.assertTrue(dependency.alive)


if __name__ == "__main__":
    unittest.main(verbosity=2)
