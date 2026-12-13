"""Opt-in, bounded-overhead resource and workload telemetry for Jarvis.

Sampling is synchronous and caller-owned: this module creates no threads,
queues, application services, or model/provider clients. It records numeric
resource data and selected lifecycle metadata only; it never accepts content.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import psutil
from core.resource_manager import read_system_commit_metrics

log = logging.getLogger(__name__)

_HEALTH_FIELDS = {
    "active_workers", "worker_count", "thread_count", "process_count",
    "queue_depth", "queue_capacity", "active_tasks", "pending",
    "started", "accepting", "accepted", "rejected", "completed",
    "handler_errors", "max_queue_depth", "pending_after_shutdown_timeout",
    "queue_wait_total_s", "queue_wait_max_s", "handler_duration_total_s",
    "handler_duration_max_s",
}
_TASK_FIELDS = {
    "task_id", "execution_id", "workload_type", "priority", "execution_route", "status",
    "queue_depth", "enqueue_rejected", "queue_wait_seconds",
    "execution_duration_seconds", "cancelled", "timed_out", "model_name",
    "model_load_seconds", "inference_seconds", "model_unload_seconds",
    "exception_type", "started_at_utc", "ended_at_utc", "resource_admission",
    "resource_lease", "retry_count",
}
_TASK_NUMBER_FIELDS = {
    "queue_depth", "queue_wait_seconds", "execution_duration_seconds",
    "model_load_seconds", "inference_seconds", "model_unload_seconds", "retry_count",
}
_TASK_BOOL_FIELDS = {"enqueue_rejected", "cancelled", "timed_out"}
_TASK_STRING_FIELDS = {"execution_id", "priority", "execution_route", "status", "model_name", "exception_type",
                      "started_at_utc", "ended_at_utc", "resource_admission", "resource_lease"}
_EXECUTION_EVENTS = {"started", "finished"}
_EXECUTION_STATUSES = {
    "RUNNING", "SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED", "REJECTED", "UNKNOWN", "UNAVAILABLE",
}
_TASK_TRACKING_STATES = {
    "TRACKED", "UNTRACKED", "IN_MEMORY_ONLY", "PERSISTENCE_UNCERTAIN",
}
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,128}$")
_SECRET_MARKER = re.compile(r"api[_-]?key|token|secret|password|credential|bearer", re.IGNORECASE)


def _safe_identifier(value: Any) -> bool:
    return isinstance(value, str) and _SAFE_IDENTIFIER.fullmatch(value) is not None \
        and _SECRET_MARKER.search(value) is None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return value
    return None


_SAFE_ADMISSION_REASONS = {
    "Waiting for wake-word initialization.",
    "admitted", "model resource profile is uncharacterized",
    "deferred under high memory pressure", "deferred under critical memory pressure",
    "insufficient available physical memory for profiled workload",
    "system commit headroom is unavailable",
    "insufficient system commit headroom for profiled workload",
    "duplicate task already holds a heavy-work lease",
    "busy with another active heavy workload",
}


def _safe_admission_reason(value: Any) -> bool:
    return isinstance(value, str) and value in _SAFE_ADMISSION_REASONS


class _PdhValueUnion(ctypes.Union):
    _fields_ = [("long_value", ctypes.c_long), ("double_value", ctypes.c_double),
                ("large_value", ctypes.c_longlong), ("wide_string", ctypes.c_wchar_p)]


class _PdhFormattedValue(ctypes.Structure):
    _fields_ = [("status", ctypes.c_ulong), ("value", _PdhValueUnion)]


class _WindowsPerformanceCounters:
    """Small PDH query for Windows commit and paging counters.

    PDH's English counter API is used so counter paths are stable on localized
    Windows installations. Any unavailable counter is reported as null.
    """

    _FMT_DOUBLE = 0x00000200

    def __init__(self) -> None:
        self._query = ctypes.c_void_p()
        self._counters: dict[str, ctypes.c_void_p] = {}
        self._pdh = None
        try:
            self._pdh = ctypes.WinDLL("pdh")  # type: ignore[attr-defined]
            self._pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t,
                                                 ctypes.POINTER(ctypes.c_void_p)]
            self._pdh.PdhOpenQueryW.restype = ctypes.c_ulong
            self._pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                                         ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
            self._pdh.PdhAddEnglishCounterW.restype = ctypes.c_ulong
            self._pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            self._pdh.PdhCollectQueryData.restype = ctypes.c_ulong
            self._pdh.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                                              ctypes.POINTER(ctypes.c_ulong),
                                                              ctypes.POINTER(_PdhFormattedValue)]
            self._pdh.PdhGetFormattedCounterValue.restype = ctypes.c_ulong
            self._pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
            self._pdh.PdhCloseQuery.restype = ctypes.c_ulong
            if self._pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._query)) != 0:
                self._pdh = None
                return
            paths = {
                "commit_bytes": r"\Memory\Committed Bytes",
                "commit_limit_bytes": r"\Memory\Commit Limit",
                "pages_per_second": r"\Memory\Pages/sec",
                "page_reads_per_second": r"\Memory\Page Reads/sec",
            }
            for name, path in paths.items():
                handle = ctypes.c_void_p()
                if self._pdh.PdhAddEnglishCounterW(self._query, path, 0, ctypes.byref(handle)) == 0:
                    self._counters[name] = handle
            self._pdh.PdhCollectQueryData(self._query)  # prime rate counters
        except Exception:
            log.debug("Windows PDH counters unavailable", exc_info=True)
            self.close()

    def sample(self) -> dict[str, int | float | None]:
        result: dict[str, int | float | None] = {
            "commit_charge_bytes": None, "commit_limit_bytes": None,
            "pages_per_second": None, "page_reads_per_second": None,
        }
        commit_charge, commit_limit = read_system_commit_metrics()
        result["commit_charge_bytes"] = commit_charge
        result["commit_limit_bytes"] = commit_limit
        if self._pdh is None or not self._counters:
            return result
        try:
            if self._pdh.PdhCollectQueryData(self._query) != 0:
                return result
            for name, counter in self._counters.items():
                formatted = _PdhFormattedValue()
                status = ctypes.c_ulong()
                rc = self._pdh.PdhGetFormattedCounterValue(
                    counter, self._FMT_DOUBLE, ctypes.byref(status), ctypes.byref(formatted)
                )
                if rc == 0 and formatted.status == 0:
                    target = name.replace("commit_bytes", "commit_charge_bytes")
                    value = formatted.value.double_value
                    result[target] = int(value) if target in ("commit_charge_bytes", "commit_limit_bytes") else value
        except Exception:
            log.debug("Windows PDH sample failed", exc_info=True)
        return result

    def close(self) -> None:
        if self._pdh is not None and self._query:
            try:
                self._pdh.PdhCloseQuery(self._query)
            except Exception:
                pass
        self._query = ctypes.c_void_p()
        self._pdh = None
        self._counters.clear()


class ResourceTelemetry:
    """Collect one system/Jarvis sample without creating background workers.

    ``jarvis_pid`` is the Jarvis root process. Recursive child processes are
    included only when a PID is explicitly supplied. CPU percentages are null
    on the first observation of each process so psutil's priming zero is not
    presented as a measurement.
    """

    def __init__(self, jarvis_pid: int | None = None, *,
                 runtime_manager: Any = None, event_bus: Any = None,
                 resource_manager: Any = None,
                 retention_metrics: Mapping[str, Any] | None = None,
                 model_residency: Mapping[str, bool] | None = None,
                 pdh: Any = None) -> None:
        self.jarvis_pid = jarvis_pid
        self.runtime_manager = runtime_manager
        self.event_bus = event_bus
        self.resource_manager = resource_manager
        self.retention_metrics = retention_metrics
        self.model_residency = model_residency
        self._pdh = pdh if pdh is not None else (_WindowsPerformanceCounters() if os.name == "nt" else None)
        self._last_sample_monotonic: float | None = None
        self._processes: dict[int, psutil.Process] = {}
        self._primed_pids: set[int] = set()
        self._previous_cpu_time: dict[int, tuple[float, float]] = {}
        self._system_cpu_primed = False
        self._process_cpu_count = psutil.cpu_count() or 1
        self._closed = False

    def sample(self) -> dict[str, Any]:
        """Return a JSON-serializable time-series record."""
        now = time.monotonic()
        interval = None if self._last_sample_monotonic is None else max(0.0, now - self._last_sample_monotonic)
        self._last_sample_monotonic = now
        memory = psutil.virtual_memory()
        if not self._system_cpu_primed:
            psutil.cpu_percent(interval=None)
            system_cpu = None
            self._system_cpu_primed = True
        else:
            system_cpu = psutil.cpu_percent(interval=None)
        if os.name == "nt":
            # psutil's Windows swap_memory implementation uses PDH too; skip
            # the duplicate query when PDH is disabled and keep it null.
            pagefile_data = None
        else:
            try:
                pagefile = psutil.swap_memory()
                pagefile_data = {"used_bytes": int(pagefile.used), "total_bytes": int(pagefile.total),
                                 "percent": float(pagefile.percent)}
            except Exception:
                pagefile_data = None

        processes = self._get_process_tree()
        process_rows: list[dict[str, Any]] = []
        aggregate = {"working_set_bytes": 0, "private_bytes": 0, "cpu_time_user_seconds": 0.0,
                     "cpu_time_system_seconds": 0.0, "threads": 0, "valid_cpu_percent_sum": 0.0,
                     "valid_cpu_percent_system_capacity_sum": 0.0, "cpu_percent_valid_count": 0}
        for process in processes:
            try:
                info = process.memory_info()
                cpu_times = process.cpu_times()
                is_primed = process.pid in self._primed_pids
                cpu_one_core = process.cpu_percent(interval=None)
                if not is_primed:
                    self._primed_pids.add(process.pid)
                    cpu_one_core = None
                # Do not substitute USS for Windows private bytes: they are
                # related but not identical measurements.
                private = getattr(info, "private", None)
                private_source = "psutil.memory_info.private" if private is not None else None
                try:
                    thread_count = process.num_threads()
                except (psutil.AccessDenied, psutil.Error, OSError):
                    thread_count = None
                cpu_total = float(cpu_times.user + cpu_times.system)
                previous = self._previous_cpu_time.get(process.pid)
                cpu_time_delta = None if previous is None else max(0.0, cpu_total - previous[0])
                cpu_interval = None if previous is None else max(0.0, now - previous[1])
                self._previous_cpu_time[process.pid] = (cpu_total, now)
                if cpu_one_core is not None:
                    aggregate["valid_cpu_percent_sum"] += cpu_one_core
                    aggregate["valid_cpu_percent_system_capacity_sum"] += cpu_one_core / self._process_cpu_count
                    aggregate["cpu_percent_valid_count"] += 1
                aggregate["working_set_bytes"] += int(info.rss)
                if private is not None:
                    aggregate["private_bytes"] += int(private)
                aggregate["cpu_time_user_seconds"] += float(cpu_times.user)
                aggregate["cpu_time_system_seconds"] += float(cpu_times.system)
                if thread_count is not None:
                    aggregate["threads"] += int(thread_count)
                process_rows.append({
                    "pid": process.pid, "parent_pid": process.ppid(),
                    "ownership_classification": "jarvis_root" if process.pid == self.jarvis_pid
                                               else "descendant_unclassified",
                    "working_set_bytes": int(info.rss), "private_bytes": int(private) if private is not None else None,
                    "private_bytes_source": private_source,
                    "cpu_time_user_seconds": float(cpu_times.user),
                    "cpu_time_system_seconds": float(cpu_times.system),
                    "cpu_time_delta_seconds": cpu_time_delta,
                    "cpu_percent_one_core": cpu_one_core,
                    "cpu_percent_system_capacity": cpu_one_core / self._process_cpu_count if cpu_one_core is not None else None,
                    "thread_count": thread_count,
                    "cpu_delta_interval_seconds": cpu_interval,
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue

        system_pdh = self._pdh.sample() if self._pdh is not None else {
            "commit_charge_bytes": None, "commit_limit_bytes": None,
            "pages_per_second": None, "page_reads_per_second": None,
        }
        commit_charge = system_pdh.get("commit_charge_bytes")
        commit_limit = system_pdh.get("commit_limit_bytes")
        cpu_valid = aggregate["cpu_percent_valid_count"] > 0
        runtime = self._optional_health(self.runtime_manager, "snapshot")
        event_bus = self._optional_health(self.event_bus, "health")
        resource_manager = self._optional_resource_snapshot(self.resource_manager)
        if resource_manager is not None:
            resource_manager["system_headroom"] = {
                "physical_ram_available_bytes": int(memory.available),
                "commit_charge_bytes": system_pdh.get("commit_charge_bytes"),
                "commit_limit_bytes": system_pdh.get("commit_limit_bytes"),
                "commit_headroom_bytes": (int(commit_limit - commit_charge)
                                          if commit_charge is not None and commit_limit is not None
                                          else None),
            }
        record = {
            "schema_version": 2, "record_type": "resource_sample", "timestamp_utc": _utc_now(),
            "sampling_interval_seconds": interval,
            "system": {
                "physical_ram_total_bytes": int(memory.total),
                "physical_ram_available_bytes": int(memory.available),
                "physical_ram_used_percent": float(memory.percent),
                "commit_charge_bytes": system_pdh.get("commit_charge_bytes"),
                "commit_limit_bytes": system_pdh.get("commit_limit_bytes"),
                "commit_percent": (100.0 * commit_charge / commit_limit
                                   if commit_charge is not None and commit_limit else None),
                "pages_per_second": system_pdh.get("pages_per_second"),
                "page_reads_per_second": system_pdh.get("page_reads_per_second"),
                "paging_activity_counters_available": system_pdh.get("pages_per_second") is not None,
                "pagefile": pagefile_data,
                "total_cpu_percent": system_cpu,
                "cpu_percent_primed": self._system_cpu_primed and system_cpu is not None,
                "logical_cpu_count": self._process_cpu_count,
            },
            "jarvis": {
                "root_pid": self.jarvis_pid,
                "process_count": len(process_rows),
                "thread_count": aggregate["threads"],
                "working_set_bytes": aggregate["working_set_bytes"] if process_rows else None,
                "private_bytes": aggregate["private_bytes"] if process_rows else None,
                "working_set_aggregation_note": "Working-set sums may double-count shared physical pages.",
                "private_bytes_aggregation_note": "Private bytes are committed private memory, not physical RAM or system commit charge.",
                "cpu_time_user_seconds": aggregate["cpu_time_user_seconds"] if process_rows else None,
                "cpu_time_system_seconds": aggregate["cpu_time_system_seconds"] if process_rows else None,
                "cpu_percent_one_core_sum": aggregate["valid_cpu_percent_sum"] if cpu_valid else None,
                "cpu_percent_system_capacity": aggregate["valid_cpu_percent_system_capacity_sum"] if cpu_valid else None,
                "cpu_percent_valid_process_count": aggregate["cpu_percent_valid_count"],
                "cpu_percent_note": "First sample for each process is omitted; one-core percentage may exceed 100.",
                "processes": process_rows,
            },
            "runtime": runtime,
            "event_bus": event_bus,
            "resource_manager": resource_manager,
            "resource_retention": self._retention_snapshot(),
        }
        return record

    def _get_process_tree(self) -> list[psutil.Process]:
        if self.jarvis_pid is None:
            return []
        try:
            root = self._processes.get(self.jarvis_pid) or psutil.Process(self.jarvis_pid)
            current = [root, *root.children(recursive=True)]
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.Error, OSError):
            return []
        result = []
        seen = set()
        for discovered in current:
            process = self._processes.get(discovered.pid, discovered)
            if process.pid not in seen:
                seen.add(process.pid)
                self._processes[process.pid] = process
                result.append(process)
        live = {p.pid for p in result}
        self._processes = {pid: process for pid, process in self._processes.items() if pid in live}
        return result

    @classmethod
    def _optional_health(cls, owner: Any, method_name: str) -> dict[str, Any] | None:
        if owner is None:
            return None
        try:
            value = getattr(owner, method_name)()
            return cls._health_snapshot(value)
        except Exception:
            log.debug("Optional %s telemetry snapshot failed", method_name, exc_info=True)
            return None

    @staticmethod
    def _health_snapshot(snapshot: Any) -> dict[str, Any] | None:
        if not isinstance(snapshot, Mapping):
            return None
        result: dict[str, Any] = {}
        for key in _HEALTH_FIELDS | {"state", "shutdown_complete", "last_exception_type",
                                    "registered_service_count", "failed_service_count",
                                    "blocked_service_count", "startup_error_count",
                                    "shutdown_failure_count", "shutdown_blocked_count"}:
            value = snapshot.get(key)
            if key in {"state", "last_exception_type"} and _safe_identifier(value):
                result[key] = value
            elif isinstance(value, (bool, int, float)) or value is None:
                if key in snapshot:
                    result[key] = value
        services = snapshot.get("services")
        if isinstance(services, Mapping):
            safe_services = {}
            for name, service in services.items():
                if not _safe_identifier(name) or not isinstance(service, Mapping):
                    continue
                item = {}
                for field in ("state", "last_exception_type"):
                    if isinstance(service.get(field), str) and _safe_identifier(service[field]):
                        item[field] = service[field]
                for field in ("optional", "restartable", "start_timed_out", "stop_timed_out",
                              "workers_confirmed_stopped", "restart_count", "start_callback_alive",
                              "stop_callback_alive"):
                    value = service.get(field)
                    if isinstance(value, (bool, int)) or value is None:
                        if field in service:
                            item[field] = value
                for field in ("dependencies", "blocked_by"):
                    values = service.get(field)
                    if isinstance(values, (list, tuple)):
                        item[field] = [value for value in values if _safe_identifier(value)]
                nested = service.get("service_health")
                if isinstance(nested, Mapping):
                    item["metrics"] = {key: value for key, value in nested.items()
                                        if key in _HEALTH_FIELDS and (isinstance(value, (bool, int, float)) or value is None)}
                safe_services[name] = item
            result["services"] = safe_services
            result["registered_service_count"] = len(safe_services)
            result["failed_service_count"] = sum(item.get("state") == "FAILED" for item in safe_services.values())
            result["blocked_service_count"] = sum(item.get("state") == "BLOCKED" for item in safe_services.values())
        for field in ("startup_order", "shutdown_failures"):
            values = snapshot.get(field)
            if isinstance(values, (list, tuple)):
                result[field] = [v for v in values if _safe_identifier(v)]
        startup_errors = snapshot.get("startup_errors")
        if isinstance(startup_errors, Mapping):
            result["startup_error_count"] = len(startup_errors)
        failures = snapshot.get("shutdown_failures")
        if isinstance(failures, (list, tuple)):
            result["shutdown_failure_count"] = len(failures)
        blocked = snapshot.get("shutdown_blocked")
        if isinstance(blocked, Mapping):
            result["shutdown_blocked_count"] = len(blocked)
            result["shutdown_blocked"] = {
                name: [v for v in values if _safe_identifier(v)]
                for name, values in blocked.items()
                if _safe_identifier(name) and isinstance(values, (list, tuple))
            }
        return result

    @staticmethod
    def _optional_resource_snapshot(owner: Any) -> dict[str, Any] | None:
        if owner is None:
            return None
        try:
            snapshot = owner.telemetry_snapshot()
            if not isinstance(snapshot, Mapping):
                return None
            pressure = snapshot.get("pressure_state")
            result: dict[str, Any] = {
                "pressure_state": pressure if pressure in {"normal", "moderate", "high", "critical"} else None,
                "wake_start_pending": snapshot.get("wake_start_pending") is True,
                "last_sample_age_seconds": _json_number(snapshot.get("last_sample_age_seconds")),
                "active_lease_count": _json_number(snapshot.get("active_lease_count")),
            }
            last = snapshot.get("last_sample")
            if isinstance(last, Mapping):
                result["last_sample"] = {k: _json_number(last.get(k)) for k in (
                    "available_mib", "available_ratio", "cpu_percent", "commit_charge_bytes",
                    "commit_limit_bytes", "commit_headroom_bytes") if k in last}
            leases = snapshot.get("active_leases")
            if isinstance(leases, (list, tuple)):
                result["active_leases"] = [{
                    key: value for key, value in lease.items()
                    if key in {"lease_id", "workload", "model_id", "active"}
                    and ((key == "active" and isinstance(value, bool))
                         or (key != "active" and _safe_identifier(value)))
                } for lease in leases if isinstance(lease, Mapping)]
            profiles = snapshot.get("profiles")
            if isinstance(profiles, (list, tuple)):
                result["profiles"] = [{
                    key: value for key, value in profile.items()
                    if key in {"workload", "model_id", "characterized", "estimated_peak_bytes", "safety_reserve_bytes"}
                    and ((key == "characterized" and isinstance(value, bool))
                         or (key in {"workload", "model_id"} and _safe_identifier(value))
                         or (key in {"estimated_peak_bytes", "safety_reserve_bytes"} and _json_number(value) is not None))
                } for profile in profiles if isinstance(profile, Mapping)]
            counts = snapshot.get("admission_counts")
            if isinstance(counts, Mapping):
                result["admission_counts"] = {k: _json_number(v) for k, v in counts.items()
                                               if k in {"admitted", "rejected"} and _json_number(v) is not None}
            reasons = snapshot.get("rejection_reasons")
            if isinstance(reasons, Mapping):
                result["rejection_reasons"] = {k: _json_number(v) for k, v in reasons.items()
                                                if _safe_admission_reason(k) and _json_number(v) is not None}
            last_admission = snapshot.get("last_admission")
            if isinstance(last_admission, Mapping):
                result["last_admission"] = {
                    key: value for key, value in last_admission.items()
                    if (key == "admitted" and isinstance(value, bool))
                    or (key == "profile_characterized" and isinstance(value, bool))
                    or (key in {"workload", "model_id"} and _safe_identifier(value))
                    or (key == "reason" and _safe_admission_reason(value))
                }
            return result
        except Exception:
            log.debug("Optional ResourceManager telemetry snapshot failed", exc_info=True)
            return None

    @staticmethod
    def _numeric_mapping(values: Mapping[str, Any] | None) -> dict[str, int | float | bool] | None:
        if values is None:
            return None
        result: dict[str, int | float | bool] = {}
        for key, value in values.items():
            if isinstance(value, (int, float, bool)):
                result[str(key)] = value
        return result

    def _retention_snapshot(self) -> dict[str, Any] | None:
        metrics = self._numeric_mapping(self.retention_metrics)
        models = None
        if self.model_residency is not None:
            models = {name: loaded for name, loaded in self.model_residency.items()
                      if _safe_identifier(name)
                      and isinstance(loaded, bool)}
        if metrics is None and models is None:
            return None
        return {"metrics": metrics, "model_loaded": models}

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._pdh is not None:
            close = getattr(self._pdh, "close", None)
            if callable(close):
                close()


class TelemetryRecorder:
    """Append-only JSONL writer for resource samples and safe task metadata."""

    def __init__(self, output_path: str | Path, *, run_id: str | None = None) -> None:
        self.output_path = Path(output_path)
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id or str(uuid.uuid4())
        self._lock = threading.Lock()
        self._closed = False

    def write(self, record: Mapping[str, Any]) -> None:
        if self._closed:
            raise RuntimeError("telemetry recorder is closed")
        payload = dict(record)
        payload.setdefault("schema_version", 2)
        payload.setdefault("run_id", self.run_id)
        with self._lock, self.output_path.open("a", encoding="utf-8", newline="\n") as output:
            output.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
            output.write("\n")

    def record_task(self, task_id: str, workload_type: str, **metadata: Any) -> None:
        """Write an allow-listed task lifecycle record; content fields are ignored."""
        if not _safe_identifier(task_id) or not _safe_identifier(workload_type):
            raise ValueError("task_id and workload_type must be opaque safe identifiers")
        safe = {}
        for key, value in metadata.items():
            if key not in _TASK_FIELDS - {"task_id", "workload_type"}:
                continue
            if key in _TASK_NUMBER_FIELDS and _json_number(value) is not None:
                safe[key] = value
            elif key in _TASK_BOOL_FIELDS and isinstance(value, bool):
                safe[key] = value
            elif key in _TASK_STRING_FIELDS and _safe_identifier(value):
                safe[key] = value
        safe.update(task_id=task_id, workload_type=workload_type)
        self.write({"record_type": "task", "timestamp_utc": _utc_now(), **safe})

    def record_execution(
        self,
        execution_id: str,
        workload_type: str,
        *,
        event: str,
        tracking_status: str,
        status: str,
        task_id: str | None = None,
        lifecycle_state: str | None = None,
        execution_route: str | None = None,
        started_at_utc: str | None = None,
        ended_at_utc: str | None = None,
        execution_duration_seconds: float | None = None,
        exception_type: str | None = None,
        failure_code: str | None = None,
    ) -> None:
        """Record content-free execution lifecycle metadata using schema v3."""
        if not _safe_identifier(execution_id) or not _safe_identifier(workload_type):
            raise ValueError("execution_id and workload_type must be opaque safe identifiers")
        if task_id is not None and not _safe_identifier(task_id):
            raise ValueError("task_id must be an opaque safe identifier when supplied")
        if event not in _EXECUTION_EVENTS or tracking_status not in _TASK_TRACKING_STATES:
            raise ValueError("invalid execution event or tracking status")
        if status not in _EXECUTION_STATUSES:
            raise ValueError("invalid execution status")

        safe: dict[str, Any] = {
            "execution_id": execution_id,
            "workload_type": workload_type,
            "event": event,
            "tracking_status": tracking_status,
            "status": status,
        }
        if task_id is not None:
            safe["task_id"] = task_id
        for key, value in (("lifecycle_state", lifecycle_state), ("execution_route", execution_route),
                           ("exception_type", exception_type), ("failure_code", failure_code),
                           ("started_at_utc", started_at_utc), ("ended_at_utc", ended_at_utc)):
            if value is not None and _safe_identifier(value):
                safe[key] = value
        if execution_duration_seconds is not None and _json_number(execution_duration_seconds) is not None:
            safe["execution_duration_seconds"] = execution_duration_seconds
        self.write({"schema_version": 3, "record_type": "execution", "timestamp_utc": _utc_now(), **safe})

    def record_execution_step(
        self,
        execution_id: str,
        *,
        step_id: str,
        operation: str,
        status: str,
        attempts: int,
        verification_passed: bool | None,
        duration_seconds: float | None,
        task_id: str | None = None,
        failure_code: str | None = None,
    ) -> None:
        """Record allow-listed step timing and verification metadata only."""
        for name, value in (("execution_id", execution_id), ("step_id", step_id), ("operation", operation)):
            if not _safe_identifier(value):
                raise ValueError(f"{name} must be an opaque safe identifier")
        if task_id is not None and not _safe_identifier(task_id):
            raise ValueError("task_id must be an opaque safe identifier when supplied")
        if status not in {"PENDING", "RUNNING", "COMPLETED", "FAILED", "SKIPPED"}:
            raise ValueError("invalid step status")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise ValueError("attempts must be a non-negative integer")
        if verification_passed is not None and not isinstance(verification_passed, bool):
            raise ValueError("verification_passed must be boolean or null")
        if duration_seconds is not None and _json_number(duration_seconds) is None:
            raise ValueError("duration_seconds must be non-negative")

        record: dict[str, Any] = {
            "schema_version": 3,
            "record_type": "execution_step",
            "timestamp_utc": _utc_now(),
            "execution_id": execution_id,
            "step_id": step_id,
            "operation": operation,
            "status": status,
            "attempts": attempts,
            "verification_passed": verification_passed,
            "duration_seconds": duration_seconds,
        }
        if task_id is not None:
            record["task_id"] = task_id
        if failure_code is not None and _safe_identifier(failure_code):
            record["failure_code"] = failure_code
        self.write(record)

    def close(self) -> None:
        self._closed = True


_runtime_recorder_lock = threading.Lock()
_runtime_recorder: TelemetryRecorder | None = None
_runtime_recorder_path: str | None = None


def get_runtime_telemetry_recorder() -> TelemetryRecorder | None:
    """Return the opt-in process recorder; no path means no runtime telemetry."""
    output_path = os.environ.get("JARVIS_TELEMETRY_PATH", "").strip()
    if not output_path:
        return None
    normalized_path = str(Path(output_path).expanduser())
    global _runtime_recorder, _runtime_recorder_path
    with _runtime_recorder_lock:
        if _runtime_recorder is None or _runtime_recorder_path != normalized_path:
            _runtime_recorder = TelemetryRecorder(normalized_path)
            _runtime_recorder_path = normalized_path
        return _runtime_recorder


class TaskTelemetrySession:
    """Synchronous, opt-in execution recorder with no sampler thread or queue."""

    def __init__(
        self,
        recorder: TelemetryRecorder | None,
        *,
        execution_id: str,
        task_id: str | None,
        workload_type: str,
        tracking_status: str,
        execution_route: str = "local",
    ) -> None:
        self.recorder = recorder
        self.execution_id = execution_id
        self.task_id = task_id
        self.workload_type = workload_type
        self.tracking_status = tracking_status
        self.execution_route = execution_route
        self.started_at_utc = _utc_now()
        self._started_monotonic = time.perf_counter()
        self._finished = False
        self._write_execution(event="started", status="RUNNING")

    def _write_execution(self, **values: Any) -> None:
        if self.recorder is None:
            return
        try:
            self.recorder.record_execution(
                self.execution_id,
                self.workload_type,
                task_id=self.task_id,
                tracking_status=self.tracking_status,
                execution_route=self.execution_route,
                started_at_utc=self.started_at_utc,
                **values,
            )
        except Exception as exc:
            log.warning("Execution telemetry write failed (%s)", type(exc).__name__)

    def finish(
        self,
        outcome: Any,
        *,
        tracking_status: str,
        lifecycle_state: str | None = None,
        exception_type: str | None = None,
    ) -> None:
        if self._finished:
            return
        self._finished = True
        status = getattr(getattr(outcome, "status", None), "value", "UNAVAILABLE")
        steps = getattr(outcome, "steps", ()) if outcome is not None else ()
        if self.recorder is not None:
            for step in steps:
                try:
                    self.recorder.record_execution_step(
                        self.execution_id,
                        task_id=self.task_id,
                        step_id=str(step.step_id),
                        operation=str(step.operation),
                        status=getattr(step.status, "value", str(step.status)),
                        attempts=int(step.attempts),
                        verification_passed=step.verification_passed,
                        duration_seconds=step.duration_seconds,
                        failure_code=step.failure_code,
                    )
                except Exception as exc:
                    log.warning("Execution-step telemetry write failed (%s)", type(exc).__name__)
        self.tracking_status = tracking_status
        self._write_execution(
            event="finished",
            status=status if status in _EXECUTION_STATUSES else "UNAVAILABLE",
            lifecycle_state=lifecycle_state,
            ended_at_utc=_utc_now(),
            execution_duration_seconds=max(0.0, time.perf_counter() - self._started_monotonic),
            exception_type=exception_type,
            failure_code=getattr(outcome, "failure_code", None) if outcome is not None else None,
        )

