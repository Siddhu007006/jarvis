"""Lifecycle coordinator for Jarvis MK37.

This module deliberately depends only on the Python standard library.  It does
not start, import, or know about any concrete Jarvis subsystem.  Existing
services should be integrated later through small adapters implementing the
ManagedService protocol.

A Python thread cannot be force-killed.  Start/stop callbacks therefore run in
tracked daemon control threads with bounded waits.  A timed-out callback stays
visible in health snapshots and blocks a new start of that service until the
old callback has actually finished.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol, Sequence


class ServiceState(str, Enum):
    NEW = "NEW"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


class RuntimeState(str, Enum):
    NEW = "NEW"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class RuntimeErrorBase(RuntimeError):
    """Base exception for runtime lifecycle errors."""


class RegistrationError(RuntimeErrorBase):
    pass


class DependencyError(RuntimeErrorBase):
    pass


class ServiceStartError(RuntimeErrorBase):
    pass


class ServiceStopError(RuntimeErrorBase):
    pass


class StartupError(RuntimeErrorBase):
    """Raised when a required service fails to start."""

    def __init__(self, service_name: str, cause: BaseException) -> None:
        self.service_name = service_name
        self.cause = cause
        super().__init__(f"Required service {service_name!r} failed to start: {cause}")


class ManagedService(Protocol):
    """Minimal cooperative service contract.

    ``start`` should initialize the service and return promptly.  Any service
    workers it creates must observe ``stop_event`` or an equivalent stop signal.
    ``request_stop`` must be idempotent and should request cancellation rather
    than waiting indefinitely.  ``join`` must return True only when all workers
    owned by the service have stopped.
    """

    def start(self, stop_event: threading.Event) -> None: ...

    def request_stop(self) -> None: ...

    def join(self, timeout_s: float) -> bool: ...

    def health(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class ServiceSpec:
    """Registration metadata for one service instance."""

    name: str
    service: ManagedService
    dependencies: tuple[str, ...] = ()
    optional: bool = False
    restartable: bool = False
    start_timeout_s: float = 10.0
    stop_timeout_s: float = 5.0

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("service name must be a non-empty string")
        if self.name in self.dependencies:
            raise ValueError(f"service {self.name!r} cannot depend on itself")
        if self.start_timeout_s <= 0:
            raise ValueError("start_timeout_s must be greater than zero")
        if self.stop_timeout_s <= 0:
            raise ValueError("stop_timeout_s must be greater than zero")
        if len(set(self.dependencies)) != len(self.dependencies):
            raise ValueError(f"service {self.name!r} has duplicate dependencies")


@dataclass
class _ServiceRecord:
    spec: ServiceSpec
    state: ServiceState = ServiceState.NEW
    stop_event: threading.Event = field(default_factory=threading.Event)
    registered_at: float = field(default_factory=time.monotonic)
    started_at: float | None = None
    stopped_at: float | None = None
    last_transition_at: float = field(default_factory=time.monotonic)
    last_exception: str | None = None
    last_exception_type: str | None = None
    start_timeout: bool = False
    stop_timeout: bool = False
    start_attempted: bool = False
    start_thread: threading.Thread | None = None
    start_done: threading.Event = field(default_factory=threading.Event)
    start_exception: BaseException | None = None
    stop_thread: threading.Thread | None = None
    stop_done: threading.Event = field(default_factory=threading.Event)
    stop_exception: BaseException | None = None
    stop_result: bool | None = None
    stop_confirmed: bool | None = None
    restart_count: int = 0
    blocked_by: tuple[str, ...] = ()
    blocked_reason: str | None = None
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


class RuntimeManager:
    """Owns service lifecycle ordering, cancellation, rollback, and health.

    Calls to ``start_all`` and ``stop_all`` are serialized.  Repeated starts
    while RUNNING and repeated stops while STOPPED are no-ops.  A service whose
    start/stop control thread has timed out cannot be started again while that
    old callback is still alive.
    """

    def __init__(self) -> None:
        self._records: dict[str, _ServiceRecord] = {}
        self._registration_order: list[str] = []
        self._state = RuntimeState.NEW
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._last_exception: str | None = None
        self._last_exception_type: str | None = None
        self._started_order: list[str] = []
        self._last_startup_errors: dict[str, str] = {}
        self._last_shutdown_failures: list[str] = []
        self._last_shutdown_blocked: dict[str, list[str]] = {}

    @property
    def state(self) -> RuntimeState:
        with self._lock:
            return self._state

    def register(self, spec: ServiceSpec) -> None:
        """Register a service before startup. Duplicate names are rejected."""
        if not isinstance(spec, ServiceSpec):
            raise TypeError("spec must be a ServiceSpec")
        self._validate_service_contract(spec)
        with self._lock:
            if self._state not in (RuntimeState.NEW, RuntimeState.STOPPED):
                raise RegistrationError("services can only be registered while runtime is NEW or STOPPED")
            if spec.name in self._records:
                raise RegistrationError(f"service {spec.name!r} is already registered")
            self._records[spec.name] = _ServiceRecord(spec=spec)
            self._registration_order.append(spec.name)

    @staticmethod
    def _validate_service_contract(spec: ServiceSpec) -> None:
        required = ("start", "request_stop", "join", "health")
        missing = [name for name in required if not callable(getattr(spec.service, name, None))]
        if missing:
            raise RegistrationError(
                f"service {spec.name!r} does not implement required methods: {', '.join(missing)}"
            )

    def _topological_order(self) -> list[str]:
        with self._lock:
            names = set(self._records)
            records = dict(self._records)
            registration_order = list(self._registration_order)

        for name, record in records.items():
            missing = [dep for dep in record.spec.dependencies if dep not in names]
            if missing:
                raise DependencyError(f"service {name!r} has unregistered dependencies: {missing}")

        temporary: set[str] = set()
        permanent: set[str] = set()
        result: list[str] = []

        def visit(name: str, chain: tuple[str, ...]) -> None:
            if name in permanent:
                return
            if name in temporary:
                cycle = " -> ".join((*chain, name))
                raise DependencyError(f"dependency cycle detected: {cycle}")
            temporary.add(name)
            for dependency in records[name].spec.dependencies:
                visit(dependency, (*chain, name))
            temporary.remove(name)
            permanent.add(name)
            result.append(name)

        for name in registration_order:
            visit(name, ())
        return result

    def validate(self) -> tuple[str, ...]:
        """Validate dependencies and return the deterministic startup order."""
        return tuple(self._topological_order())

    def start_all(self) -> dict[str, Any]:
        with self._lifecycle_lock:
            # Validate the dependency graph before changing runtime state. A
            # configuration error must not strand the manager in STARTING.
            order = self._topological_order()
            with self._lock:
                if self._state == RuntimeState.RUNNING:
                    return self.snapshot()
                if self._state in (RuntimeState.STARTING, RuntimeState.STOPPING):
                    raise RuntimeErrorBase(f"cannot start runtime while it is {self._state.value}")
            self._ensure_no_live_control_threads()
            self._ensure_restartable(order)
            with self._lock:
                self._state = RuntimeState.STARTING
                self._last_exception = None
                self._last_exception_type = None
                self._last_startup_errors = {}
                self._last_shutdown_failures = []
                self._last_shutdown_blocked = {}
            started_this_cycle: list[str] = []

            for name in order:
                record = self._records[name]
                unavailable = [
                    dependency
                    for dependency in record.spec.dependencies
                    if self._records[dependency].state != ServiceState.RUNNING
                ]
                if unavailable:
                    error = DependencyError(
                        f"dependencies are not running for {name!r}: {unavailable}"
                    )
                    self._set_failure(record, error)
                    self._last_startup_errors[name] = str(error)
                    if record.spec.optional:
                        continue
                    self._rollback(started_this_cycle)
                    self._set_runtime_failure(error)
                    raise StartupError(name, error) from error

                previous_start_thread = record.start_thread
                try:
                    self._start_one(record)
                except BaseException as exc:
                    self._set_failure(record, exc)
                    self._last_startup_errors[name] = str(exc)
                    # Only compensate when this invocation actually launched
                    # a new start callback. Preflight/restart-policy failures
                    # must not issue a second stop to an already-stopped service.
                    if record.start_thread is not previous_start_thread:
                        self._stop_one(record)
                    if record.spec.optional:
                        continue
                    self._rollback(started_this_cycle)
                    self._set_runtime_failure(exc)
                    raise StartupError(name, exc) from exc
                else:
                    started_this_cycle.append(name)

            with self._lock:
                self._started_order = started_this_cycle
                self._state = RuntimeState.RUNNING
            return self.snapshot()

    def _start_one(self, record: _ServiceRecord) -> None:
        with record.lock:
            if record.state == ServiceState.RUNNING:
                return
            if record.state in (ServiceState.STARTING, ServiceState.STOPPING):
                raise RuntimeErrorBase(f"service {record.spec.name!r} is already {record.state.value}")
            if record.start_thread is not None and record.start_thread.is_alive():
                raise RuntimeErrorBase(
                    f"previous start callback for {record.spec.name!r} is still alive; refusing duplicate start"
                )
            if record.stop_thread is not None and record.stop_thread.is_alive():
                raise RuntimeErrorBase(
                    f"previous stop callback for {record.spec.name!r} is still alive; refusing duplicate start"
                )
            if record.start_attempted and record.stop_confirmed is False:
                raise RuntimeErrorBase(
                    f"service {record.spec.name!r} cannot restart because its previous workers "
                    "were not confirmed stopped"
                )
            if record.start_attempted and record.state in (ServiceState.STOPPED, ServiceState.FAILED) and not record.spec.restartable:
                raise RuntimeErrorBase(f"service {record.spec.name!r} is not restartable")
            if record.start_attempted:
                record.restart_count += 1
            record.stop_event = threading.Event()
            record.start_done = threading.Event()
            record.start_exception = None
            record.start_timeout = False
            record.stop_timeout = False
            record.start_attempted = True
            record.stop_confirmed = None
            record.state = ServiceState.STARTING
            record.last_transition_at = time.monotonic()
            record.stopped_at = None

        def invoke_start() -> None:
            try:
                record.spec.service.start(record.stop_event)
            except BaseException as exc:  # captured for the lifecycle owner
                record.start_exception = exc
            finally:
                record.start_done.set()

        thread = threading.Thread(
            target=invoke_start,
            name=f"runtime-start-{record.spec.name}",
            daemon=True,
        )
        record.start_thread = thread
        thread.start()

        if not record.start_done.wait(record.spec.start_timeout_s):
            error = TimeoutError(
                f"service {record.spec.name!r} start callback exceeded "
                f"{record.spec.start_timeout_s:.2f}s"
            )
            record.stop_event.set()
            record.start_timeout = True
            self._set_failure(record, error)
            raise error

        if record.start_exception is not None:
            raise ServiceStartError(
                f"service {record.spec.name!r} raised during start: {record.start_exception}"
            ) from record.start_exception

        with record.lock:
            # A stop request can be set only by this manager's lifecycle path.
            if record.stop_event.is_set():
                raise RuntimeErrorBase(f"service {record.spec.name!r} was cancelled during startup")
            record.state = ServiceState.RUNNING
            record.started_at = time.monotonic()
            record.last_transition_at = record.started_at

    def _stop_one(self, record: _ServiceRecord) -> bool:
        with record.lock:
            if record.state in (ServiceState.NEW, ServiceState.STOPPED) and not record.start_attempted:
                return True
            if record.state == ServiceState.STOPPED and record.stop_thread is None:
                return True
            record.stop_event.set()
            record.state = ServiceState.STOPPING
            record.last_transition_at = time.monotonic()
            record.stop_done = threading.Event()
            record.stop_exception = None
            record.stop_result = None

            existing = record.stop_thread
            if existing is not None and existing.is_alive():
                stop_thread = existing
            else:
                record.stop_timeout = False
                def invoke_stop() -> None:
                    deadline = time.monotonic() + record.spec.stop_timeout_s
                    try:
                        record.spec.service.request_stop()
                        # A start callback that timed out may still be running.
                        # Wait for it to return before joining service workers.
                        start_thread = record.start_thread
                        if start_thread is not None and start_thread.is_alive():
                            remaining = max(0.0, deadline - time.monotonic())
                            if not record.start_done.wait(remaining):
                                raise TimeoutError(
                                    f"service {record.spec.name!r} start callback is still alive during stop"
                                )
                        remaining = max(0.0, deadline - time.monotonic())
                        if remaining <= 0:
                            raise TimeoutError(
                                f"service {record.spec.name!r} exhausted its stop deadline"
                            )
                        stopped = record.spec.service.join(remaining)
                        if not stopped:
                            raise TimeoutError(
                                f"service {record.spec.name!r} workers did not stop within "
                                f"{record.spec.stop_timeout_s:.2f}s"
                            )
                        health = record.spec.service.health()
                        if (
                            isinstance(health, Mapping)
                            and self._health_reports_live_workers(health)
                        ):
                            raise RuntimeError(
                                f"service {record.spec.name!r} reported live workers "
                                "after its join completed"
                            )
                        record.stop_result = True
                        with record.lock:
                            record.stop_confirmed = True
                            record.state = ServiceState.STOPPED
                            record.stopped_at = time.monotonic()
                            record.last_transition_at = record.stopped_at
                    except BaseException as exc:  # captured for the lifecycle owner
                        record.stop_exception = exc
                        with record.lock:
                            record.stop_confirmed = False
                            record.state = ServiceState.FAILED
                            record.last_exception = str(exc)
                            record.last_exception_type = type(exc).__name__
                            record.stop_timeout = isinstance(exc, TimeoutError)
                            record.last_transition_at = time.monotonic()
                    finally:
                        record.stop_done.set()

                stop_thread = threading.Thread(
                    target=invoke_stop,
                    name=f"runtime-stop-{record.spec.name}",
                    daemon=True,
                )
                record.stop_thread = stop_thread
                stop_thread.start()

        completed = record.stop_done.wait(record.spec.stop_timeout_s)
        if not completed:
            # Avoid overwriting a just-completed successful stop at the timeout
            # boundary.
            if record.stop_done.is_set():
                completed = True
            else:
                error = TimeoutError(
                    f"service {record.spec.name!r} stop operation exceeded "
                    f"{record.spec.stop_timeout_s:.2f}s; callback remains tracked"
                )
                self._set_failure(record, error, stop_timeout=True)
                return False
        if record.stop_exception is not None:
            return False
        return record.stop_result is True

    def _rollback(self, started: Sequence[str]) -> None:
        self._stop_services(set(started))
        with self._lock:
            self._started_order = []

    def stop_all(self) -> dict[str, Any]:
        with self._lifecycle_lock:
            with self._lock:
                if self._state == RuntimeState.STOPPED:
                    return self.snapshot()
                if self._state == RuntimeState.NEW:
                    self._state = RuntimeState.STOPPED
                    return self.snapshot()
                self._state = RuntimeState.STOPPING

            try:
                order = self._topological_order()
            except DependencyError:
                order = list(self._registration_order)

            candidates = {
                name for name, record in self._records.items()
                if record.start_attempted and record.state != ServiceState.STOPPED
            }
            failures, blocked = self._stop_services(candidates, order)

            with self._lock:
                self._started_order = []
                self._last_shutdown_failures = list(failures)
                self._last_shutdown_blocked = dict(blocked)
                if failures:
                    self._state = RuntimeState.FAILED
                    self._last_exception = (
                        f"services failed to stop cleanly: {failures}; "
                        f"blocked dependencies: {blocked}"
                    )
                    self._last_exception_type = "ServiceStopError"
                elif blocked:
                    self._state = RuntimeState.FAILED
                    self._last_exception = f"dependencies retained for surviving services: {blocked}"
                    self._last_exception_type = "ServiceStopError"
                else:
                    self._state = RuntimeState.STOPPED
            return self.snapshot()

    @staticmethod
    def _health_reports_live_workers(health: Mapping[str, Any]) -> bool:
        """Recognize common worker-liveness fields in a service health mapping."""
        for key in ("worker_alive", "workers_alive", "active_workers", "live_workers"):
            value = health.get(key)
            if isinstance(value, bool) and value:
                return True
            if isinstance(value, (int, float)) and value > 0:
                return True
        workers = health.get("workers")
        if isinstance(workers, Mapping):
            return RuntimeManager._health_reports_live_workers(workers)
        if isinstance(workers, (list, tuple)):
            return any(
                isinstance(worker, Mapping)
                and (worker.get("alive") is True or worker.get("is_alive") is True)
                for worker in workers
            )
        return False

    def _stop_services(
        self,
        candidates: set[str],
        order: Sequence[str] | None = None,
    ) -> tuple[list[str], dict[str, list[str]]]:
        """Stop candidates in reverse dependency order, retaining live dependencies."""
        if order is None:
            try:
                order = self._topological_order()
            except DependencyError:
                order = list(self._registration_order)

        dependents_by_service: dict[str, list[str]] = {name: [] for name in order}
        for dependent_name in order:
            for dependency_name in self._records[dependent_name].spec.dependencies:
                dependents_by_service.setdefault(dependency_name, []).append(dependent_name)

        failures: list[str] = []
        blocked: dict[str, list[str]] = {}
        for name in reversed(order):
            if name not in candidates:
                continue
            record = self._records[name]
            with record.lock:
                needs_stop = record.start_attempted and record.state != ServiceState.STOPPED
            if not needs_stop:
                continue

            surviving_dependents = []
            for dependent_name in dependents_by_service.get(name, []):
                dependent = self._records[dependent_name]
                with dependent.lock:
                    dependent_survives = (
                        dependent.start_attempted
                        and dependent.state != ServiceState.STOPPED
                    )
                if dependent_survives:
                    surviving_dependents.append(dependent_name)

            if surviving_dependents:
                reason = tuple(sorted(surviving_dependents))
                with record.lock:
                    record.state = ServiceState.BLOCKED
                    record.stop_confirmed = False
                    record.blocked_by = reason
                    record.blocked_reason = (
                        "retained because dependent service(s) have not "
                        "confirmed shutdown: " + ", ".join(reason)
                    )
                    record.last_transition_at = time.monotonic()
                blocked[name] = list(reason)
                continue

            with record.lock:
                record.blocked_by = ()
                record.blocked_reason = None
            if not self._stop_one(record):
                failures.append(name)

        with self._lock:
            self._last_shutdown_failures = list(failures)
            self._last_shutdown_blocked = dict(blocked)
        return failures, blocked

    def _ensure_restartable(self, order: Sequence[str]) -> None:
        for name in order:
            record = self._records[name]
            with record.lock:
                if record.start_attempted and record.stop_confirmed is False:
                    raise RuntimeErrorBase(
                        f"service {name!r} cannot restart because its previous workers "
                        "were not confirmed stopped"
                    )
                if (
                    record.start_attempted
                    and record.state in (ServiceState.STOPPED, ServiceState.FAILED)
                    and not record.spec.restartable
                ):
                    raise RuntimeErrorBase(f"service {name!r} is not restartable")

    def _ensure_no_live_control_threads(self) -> None:
        live: list[str] = []
        for name, record in self._records.items():
            for thread in (record.start_thread, record.stop_thread):
                if thread is not None and thread.is_alive():
                    live.append(f"{name}:{thread.name}")
        if live:
            raise RuntimeErrorBase(
                "cannot start runtime while previous lifecycle callbacks remain alive: "
                + ", ".join(live)
            )

    @staticmethod
    def _set_failure(
        record: _ServiceRecord,
        error: BaseException,
        *,
        stop_timeout: bool = False,
    ) -> None:
        with record.lock:
            record.state = ServiceState.FAILED
            record.last_exception = str(error)
            record.last_exception_type = type(error).__name__
            record.stop_timeout = record.stop_timeout or stop_timeout
            record.last_transition_at = time.monotonic()

    def _set_runtime_failure(self, error: BaseException) -> None:
        with self._lock:
            self._state = RuntimeState.FAILED
            self._last_exception = str(error)
            self._last_exception_type = type(error).__name__

    def snapshot(self) -> dict[str, Any]:
        """Return a serializable, point-in-time runtime/service health snapshot."""
        with self._lock:
            runtime_state = self._state.value
            last_exception = self._last_exception
            last_exception_type = self._last_exception_type
            startup_errors = dict(self._last_startup_errors)
            names = list(self._registration_order)

        services: dict[str, Any] = {}
        for name in names:
            record = self._records[name]
            with record.lock:
                data: dict[str, Any] = {
                    "state": record.state.value,
                    "dependencies": list(record.spec.dependencies),
                    "optional": record.spec.optional,
                    "restartable": record.spec.restartable,
                    "started_at_monotonic": record.started_at,
                    "stopped_at_monotonic": record.stopped_at,
                    "last_transition_at_monotonic": record.last_transition_at,
                    "last_exception": record.last_exception,
                    "last_exception_type": record.last_exception_type,
                    "start_timed_out": record.start_timeout,
                    "stop_timed_out": record.stop_timeout,
                    "workers_confirmed_stopped": record.stop_confirmed,
                    "blocked_by": list(record.blocked_by),
                    "blocked_reason": record.blocked_reason,
                    "restart_count": record.restart_count,
                    "start_callback_alive": bool(record.start_thread and record.start_thread.is_alive()),
                    "stop_callback_alive": bool(record.stop_thread and record.stop_thread.is_alive()),
                }
            try:
                service_health = record.spec.service.health()
                data["service_health"] = dict(service_health) if isinstance(service_health, Mapping) else service_health
            except BaseException as exc:
                data["service_health_error"] = f"{type(exc).__name__}: {exc}"
            if name in startup_errors:
                data["startup_error"] = startup_errors[name]
            services[name] = data

        return {
            "state": runtime_state,
            "shutdown_complete": runtime_state == RuntimeState.STOPPED.value,
            "last_exception": last_exception,
            "last_exception_type": last_exception_type,
            "startup_errors": startup_errors,
            "shutdown_failures": list(self._last_shutdown_failures),
            "shutdown_blocked": {
                name: list(dependents)
                for name, dependents in self._last_shutdown_blocked.items()
            },
            "startup_order": list(self._started_order),
            "services": services,
        }

    # Convenient aliases for callers that prefer singular lifecycle names.
    def start(self) -> dict[str, Any]:
        return self.start_all()

    def stop(self) -> dict[str, Any]:
        return self.stop_all()
