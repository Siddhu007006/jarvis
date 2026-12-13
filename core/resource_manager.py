"""Resource-aware admission control for optional local Jarvis workloads.

This module intentionally never manipulates other applications.  It observes
local pressure and admits or defers Jarvis-owned expensive work (STT/vision).
"""

from __future__ import annotations

import logging
import ctypes
import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from uuid import uuid4

import psutil

log = logging.getLogger(__name__)


class MemoryPressure(str, Enum):
    NORMAL = "normal"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class ResourceSnapshot:
    available_mib: float
    available_ratio: float
    cpu_percent: float
    pressure: MemoryPressure
    commit_charge_bytes: int | None = None
    commit_limit_bytes: int | None = None
    commit_headroom_bytes: int | None = None


@dataclass(frozen=True)
class ModelResourceProfile:
    """Explicit, measured resource profile; absent values mean uncharacterized."""

    workload: str
    model_id: str
    estimated_peak_bytes: int | None = None
    safety_reserve_bytes: int | None = None
    measurement_reference: str | None = None

    def __post_init__(self) -> None:
        if not self.workload.strip() or not self.model_id.strip():
            raise ValueError("workload and model_id must be non-empty")
        for name, value in (("estimated_peak_bytes", self.estimated_peak_bytes),
                            ("safety_reserve_bytes", self.safety_reserve_bytes)):
            if value is not None and value < 0:
                raise ValueError(f"{name} cannot be negative")

    @property
    def characterized(self) -> bool:
        return (
            self.estimated_peak_bytes is not None
            and self.safety_reserve_bytes is not None
            and bool(self.measurement_reference and self.measurement_reference.strip())
        )


@dataclass(frozen=True)
class AdmissionRequest:
    task_id: str
    workload: str
    model_id: str

    def __post_init__(self) -> None:
        if not self.task_id.strip() or not self.workload.strip() or not self.model_id.strip():
            raise ValueError("task_id, workload, and model_id must be non-empty")


class AdmissionLease:
    """Exclusive, idempotently releasable lease for one heavy local operation."""

    def __init__(self, manager: "ResourceManager", lease_id: str, task_id: str,
                 workload: str, model_id: str) -> None:
        self.lease_id = lease_id
        self.task_id = task_id
        self.workload = workload
        self.model_id = model_id
        self._manager = manager
        self._released = False
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        with self._lock:
            return not self._released

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._manager._release_lease(self.lease_id)

    def __enter__(self) -> "AdmissionLease":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.release()


class WakeStartupReservation:
    """Marks an existing wake-model startup for coordinating subsequent work."""

    def __init__(self, manager: "ResourceManager", reservation_id: str) -> None:
        self._manager = manager
        self._reservation_id = reservation_id
        self._released = False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._manager._release_wake_startup(self._reservation_id)


@dataclass(frozen=True)
class AdmissionDecision:
    admitted: bool
    reason: str
    request: AdmissionRequest
    profile: ModelResourceProfile | None
    snapshot: ResourceSnapshot
    required_headroom_bytes: int | None = None
    lease: AdmissionLease | None = None


CHARACTERIZATION_MAX_COMMIT = 2_147_483_648
CHARACTERIZATION_LIFETIME_S = 180.0
CHARACTERIZATION_CLEANUP_S = 8.0
CHARACTERIZATION_STALE_S = 1.0
WHISPER_CHARACTERIZATION_MODEL = "faster-whisper:base"
WHISPER_SMALL_CHARACTERIZATION_MODEL = "faster-whisper:small"
KOKORO_CHARACTERIZATION_MODEL = "kokoro:v1.0:bf_isabella"


@dataclass(frozen=True)
class CharacterizationSample:
    started: float
    snapshot: ResourceSnapshot


class CharacterizationLease(AdmissionLease):
    """Exclusive diagnostic reservation, released only with cleanup evidence."""

    def __init__(self, manager, run_id, fingerprint, budget, physical_floor, commit_floor, now,
                 model_id=WHISPER_CHARACTERIZATION_MODEL):
        super().__init__(manager, uuid4().hex, run_id, "characterization", model_id)
        self.fingerprint = fingerprint
        self.budget = budget
        self.physical_floor = physical_floor
        self.commit_floor = commit_floor
        self.deadline = now + CHARACTERIZATION_LIFETIME_S
        self.work_deadline = self.deadline - CHARACTERIZATION_CLEANUP_S
        self._instance = None
        self._bound = False
        self._cleanup_attested = False
        self._revoked = None

    def attach(self, instance):
        with self._lock:
            if (self._released or self._revoked or self._instance is not None
                    or not instance or time.monotonic() >= self.work_deadline):
                raise RuntimeError("characterization launch rejected")
            self._instance = instance

    def bind(self, instance, fingerprint, verified_cap):
        with self._lock:
            if (self._released or self._revoked or self._bound or self._instance != instance
                    or time.monotonic() >= self.work_deadline or not instance
                    or fingerprint != self.fingerprint or verified_cap != self.budget):
                raise RuntimeError("characterization binding rejected")
            self._bound = True

    def attest_cleanup(self, instance):
        with self._lock:
            if self._instance == instance and instance is not None:
                self._cleanup_attested = True

    @property
    def revoked(self):
        with self._lock:
            return self._revoked

    def revoke(self, reason):
        with self._lock:
            if not self._released and self._revoked is None:
                self._revoked = reason
            return self._revoked

    def safety_failure(self, sample, now):
        if now >= self.work_deadline:
            return "LEASE_DEADLINE"
        if sample is None or not 0 <= now - sample.started < CHARACTERIZATION_STALE_S:
            return "STALE_SAFETY_SAMPLE"
        snapshot = sample.snapshot
        if (type(snapshot.commit_headroom_bytes) is not int or snapshot.commit_headroom_bytes < 0
                or not 0 <= snapshot.available_mib < float("inf")):
            return "INVALID_SAFETY_SAMPLE"
        if (snapshot.pressure != MemoryPressure.NORMAL
                or not snapshot.available_mib * (1 << 20) >= self.physical_floor
                or snapshot.commit_headroom_bytes < self.commit_floor):
            return "PRESSURE_REVOKED"
        return None

    def release(self):
        raise RuntimeError("characterization requires verified cleanup")

    def finish(self, *, cleanup_verified):
        with self._lock:
            if not cleanup_verified or (self._instance is not None and not self._cleanup_attested):
                if self._revoked is None:
                    self._revoked = "CLEANUP_UNVERIFIED"
                return False
            self._released = True
        self._manager._release_lease(self.lease_id)
        return True


@dataclass(frozen=True)
class CharacterizationDecision:
    reason: str
    lease: CharacterizationLease | None = None


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong), ("commit_total", ctypes.c_size_t),
        ("commit_limit", ctypes.c_size_t), ("commit_peak", ctypes.c_size_t),
        ("physical_total", ctypes.c_size_t), ("physical_available", ctypes.c_size_t),
        ("system_cache", ctypes.c_size_t), ("kernel_total", ctypes.c_size_t),
        ("kernel_paged", ctypes.c_size_t), ("kernel_nonpaged", ctypes.c_size_t),
        ("page_size", ctypes.c_size_t), ("handle_count", ctypes.c_ulong),
        ("process_count", ctypes.c_ulong), ("thread_count", ctypes.c_ulong),
    ]


def read_system_commit_metrics() -> tuple[int | None, int | None]:
    """Return Windows system commit charge/limit using GetPerformanceInfo."""
    if os.name != "nt":
        return None, None
    try:
        api = ctypes.WinDLL("psapi")  # type: ignore[attr-defined]
        api.GetPerformanceInfo.argtypes = [ctypes.POINTER(_PerformanceInformation), ctypes.c_ulong]
        api.GetPerformanceInfo.restype = ctypes.c_int
        info = _PerformanceInformation()
        info.cb = ctypes.sizeof(info)
        if not api.GetPerformanceInfo(ctypes.byref(info), info.cb):
            return None, None
        return int(info.commit_total * info.page_size), int(info.commit_limit * info.page_size)
    except Exception:
        log.debug("Windows commit metrics unavailable", exc_info=True)
        return None, None


class ResourceManager:
    """Applies hysteresis and a cooldown to model admission decisions."""

    # Enter thresholds; recovery uses the next lower threshold plus 15%.
    _ENTER_MIB = {
        MemoryPressure.CRITICAL: 768,
        MemoryPressure.HIGH: 1536,
        MemoryPressure.MODERATE: 3072,
    }
    # Opt-in, measured on the compact Black Prince DXGI preview. The startup
    # envelopes round up the process peak plus the largest DXGI allocation.
    # Reserve another 128 MiB in case headroom drops between pressure samples.
    # See BlackPrince/runtime/RENDER_PROFILE.md for the measurements and scope.
    _AVATAR_PHYSICAL_START_MIB = 576 + 128
    _AVATAR_COMMIT_START_MIB = 640 + 128

    @classmethod
    def compact_avatar_block(cls, snapshot: ResourceSnapshot, *, startup: bool) -> str | None:
        reserve = cls._ENTER_MIB[MemoryPressure.CRITICAL]
        physical = reserve + (cls._AVATAR_PHYSICAL_START_MIB if startup else 0)
        commit = (reserve + (cls._AVATAR_COMMIT_START_MIB if startup else 0)) * (1 << 20)
        if snapshot.pressure == MemoryPressure.CRITICAL:
            return "ResourceManager reports critical memory pressure."
        if not physical <= snapshot.available_mib < float("inf"):
            return "ResourceManager found insufficient physical headroom for compact 3D."
        if type(snapshot.commit_headroom_bytes) is not int:
            return "ResourceManager could not measure system commit headroom for compact 3D."
        if snapshot.commit_headroom_bytes < commit:
            return "ResourceManager found insufficient system commit headroom for compact 3D."
        return None

    def request_compact_avatar_start(self, task_id: str) -> AdmissionDecision:
        """Permit the compact preview's bounded startup on the common heavy-work slot."""
        request = AdmissionRequest(task_id, "avatar-startup", "black-prince-live-v2-compact")
        snapshot = self.sample()
        with self._lock:
            reason = self.compact_avatar_block(snapshot, startup=True)
            if reason is None and self._wake_startups:
                reason = "Waiting for wake-word initialization."
            if reason is None and self._active_lease is not None:
                reason = "Another heavy workload is starting or executing."
            if reason is not None:
                return self._record_admission(AdmissionDecision(False, reason, request, None, snapshot))
            lease = AdmissionLease(self, uuid4().hex, task_id, request.workload, request.model_id)
            self._active_lease = lease
            return self._record_admission(AdmissionDecision(True, "admitted", request, None, snapshot, lease=lease))

    def __init__(self, cooldown_seconds: float = 60.0) -> None:
        self._cooldown_seconds = cooldown_seconds
        self._lock = threading.RLock()
        self._pressure = MemoryPressure.NORMAL
        self._last_transition = 0.0
        self._profiles: dict[tuple[str, str], ModelResourceProfile] = {}
        self._active_lease: AdmissionLease | None = None
        self._wake_startups: set[str] = set()
        self._last_snapshot: ResourceSnapshot | None = None
        self._last_sample_monotonic: float | None = None
        self._admission_counts = {"admitted": 0, "rejected": 0}
        self._rejection_reasons: dict[str, int] = {}
        self._last_admission: dict[str, object] | None = None

    def sample(self) -> ResourceSnapshot:
        memory = psutil.virtual_memory()
        available_mib = memory.available / (1024 * 1024)
        candidate = self._candidate(available_mib)
        now = time.monotonic()
        with self._lock:
            # Escalate immediately. Recover only after a stable cooldown and
            # extra headroom, preventing rapid model load/unload oscillation.
            if self._severity(candidate) > self._severity(self._pressure):
                self._set_pressure(candidate, now)
            elif self._severity(candidate) < self._severity(self._pressure):
                if now - self._last_transition >= self._cooldown_seconds and self._has_recovery_headroom(available_mib):
                    self._set_pressure(candidate, now)
            pressure = self._pressure
        commit_charge, commit_limit = read_system_commit_metrics()
        commit_headroom = (commit_limit - commit_charge
                           if commit_charge is not None and commit_limit is not None else None)
        snapshot = ResourceSnapshot(
            available_mib, memory.available / memory.total,
            psutil.cpu_percent(interval=None), pressure,
            commit_charge, commit_limit, commit_headroom,
        )
        with self._lock:
            self._last_snapshot = snapshot
            self._last_sample_monotonic = now
        return snapshot

    def reserve_wake_startup(self) -> WakeStartupReservation:
        """Signal that an existing wake startup is in progress without delaying it.

        This is a coordination marker, not admission or a resource profile.
        Existing work keeps running. Subsequent managed heavy starts defer.
        """
        reservation_id = uuid4().hex
        with self._lock:
            self._wake_startups.add(reservation_id)
        return WakeStartupReservation(self, reservation_id)

    def _release_wake_startup(self, reservation_id: str) -> None:
        with self._lock:
            self._wake_startups.discard(reservation_id)

    @property
    def wake_start_pending(self) -> bool:
        with self._lock:
            return bool(self._wake_startups)

    def register_model_profile(self, profile: ModelResourceProfile) -> None:
        """Register a measured profile. This method supplies no default estimates."""
        if not isinstance(profile, ModelResourceProfile):
            raise TypeError("profile must be a ModelResourceProfile")
        with self._lock:
            key = (profile.workload, profile.model_id)
            existing = self._profiles.get(key)
            if existing is not None and existing != profile:
                raise ValueError(f"conflicting model profile already registered for {key}")
            self._profiles[key] = profile

    def characterization_sample(self):
        # Timestamp acquisition, so a blocked system query cannot publish stale
        # values with an apparently fresh completion timestamp.
        started = time.monotonic()
        return CharacterizationSample(started, self.sample())

    def request_characterization(self, *, run_id, fingerprint, max_commit_bytes, page_size, baseline,
                                 model_id=WHISPER_CHARACTERIZATION_MODEL):
        """Reserve the exclusive slot for an allowlisted offline diagnostic."""
        if (not isinstance(run_id, str) or not run_id.strip() or len(run_id) > 64
                or not isinstance(model_id, str)
                or model_id not in (WHISPER_CHARACTERIZATION_MODEL, WHISPER_SMALL_CHARACTERIZATION_MODEL,
                                    KOKORO_CHARACTERIZATION_MODEL)
                or not isinstance(fingerprint, str) or len(fingerprint) != 64
                or any(c not in "0123456789abcdef" for c in fingerprint)
                or type(max_commit_bytes) is not int or not 0 < max_commit_bytes <= CHARACTERIZATION_MAX_COMMIT
                or type(page_size) is not int or page_size <= 0 or page_size & (page_size - 1)
                or not isinstance(baseline, tuple) or not 2 <= len(baseline) <= 64
                or any(not isinstance(sample, CharacterizationSample) for sample in baseline)):
            return CharacterizationDecision("INVALID_CHARACTERIZATION_REQUEST")

        samples = baseline
        fresh = samples[-1]
        with self._lock:
            now = time.monotonic()
            if self._active_lease is not None or self._wake_startups:
                return CharacterizationDecision("HEAVY_WORK_BUSY")
            timestamps = tuple(s.started for s in samples)
            if (not 0 <= now - fresh.started < CHARACTERIZATION_STALE_S
                    or not 10 <= timestamps[-1] - timestamps[0] <= 12
                    or any(not 0 < b - a < CHARACTERIZATION_STALE_S
                           for a, b in zip(timestamps, timestamps[1:]))):
                return CharacterizationDecision("STALE_SAFETY_SAMPLE")
            physical = tuple(s.snapshot.available_mib * (1 << 20) for s in samples)
            commit = tuple(s.snapshot.commit_headroom_bytes for s in samples)
            if (any(type(c) is not int or c < 0 for c in commit)
                    or any(not 0 <= p < float("inf") for p in physical)):
                return CharacterizationDecision("INVALID_SAFETY_SAMPLE")
            if any(s.snapshot.pressure != MemoryPressure.NORMAL for s in samples):
                return CharacterizationDecision("BLOCKED_INSUFFICIENT_HEADROOM")
            reserve = self._ENTER_MIB[MemoryPressure.MODERATE] * (1 << 20)
            physical_floor = reserve + int(max(physical) - min(physical) + 0.999999)
            commit_floor = 3 * (1 << 30) + max(commit) - min(commit)
            raw = min(max_commit_bytes, int(min(physical)) - physical_floor,
                      min(commit) - commit_floor)
            budget = raw // page_size * page_size
            if budget <= 0:
                return CharacterizationDecision("BLOCKED_INSUFFICIENT_HEADROOM")
            lease = CharacterizationLease(self, run_id, fingerprint, budget, physical_floor, commit_floor, now,
                                          model_id=model_id)
            self._active_lease = lease
            return CharacterizationDecision("ADMITTED_CHARACTERIZATION", lease)

    def request_admission(self, request: AdmissionRequest) -> AdmissionDecision:
        """Admit one profiled local workload against RAM and commit headroom."""
        if not isinstance(request, AdmissionRequest):
            raise TypeError("request must be an AdmissionRequest")
        snapshot = self.sample()
        with self._lock:
            profile = self._profiles.get((request.workload, request.model_id))
            if profile is None or not profile.characterized:
                return self._record_admission(AdmissionDecision(
                    False, "model resource profile is uncharacterized",
                    request, profile, snapshot,
                ))
            required = profile.estimated_peak_bytes + profile.safety_reserve_bytes
            if snapshot.pressure in (MemoryPressure.HIGH, MemoryPressure.CRITICAL):
                return self._record_admission(AdmissionDecision(
                    False, f"deferred under {snapshot.pressure.value} memory pressure",
                    request, profile, snapshot, required,
                ))
            available_bytes = int(snapshot.available_mib * 1024 * 1024)
            if available_bytes < required:
                return self._record_admission(AdmissionDecision(
                    False, "insufficient available physical memory for profiled workload",
                    request, profile, snapshot, required,
                ))
            if snapshot.commit_headroom_bytes is None:
                return self._record_admission(AdmissionDecision(
                    False, "system commit headroom is unavailable",
                    request, profile, snapshot, required,
                ))
            if snapshot.commit_headroom_bytes < required:
                return self._record_admission(AdmissionDecision(
                    False, "insufficient system commit headroom for profiled workload",
                    request, profile, snapshot, required,
                ))
            if self._wake_startups:
                return self._record_admission(AdmissionDecision(
                    False, "Waiting for wake-word initialization.", request, profile, snapshot, required,
                ))
            if self._active_lease is not None:
                if self._active_lease.task_id == request.task_id:
                    reason = "duplicate task already holds a heavy-work lease"
                else:
                    reason = f"busy with task {self._active_lease.task_id}"
                return self._record_admission(AdmissionDecision(
                    False, reason, request, profile, snapshot, required,
                ))
            lease = AdmissionLease(
                self, uuid4().hex, request.task_id, request.workload, request.model_id
            )
            self._active_lease = lease
            return self._record_admission(AdmissionDecision(
                True, "admitted", request, profile, snapshot, required, lease,
            ))

    def _record_admission(self, decision: AdmissionDecision) -> AdmissionDecision:
        """Record bounded, content-free decision metadata without changing policy."""
        self._admission_counts["admitted" if decision.admitted else "rejected"] += 1
        reason = decision.reason
        if reason.startswith("busy with task "):
            reason = "busy with another active heavy workload"
        self._last_admission = {
            "admitted": decision.admitted,
            "workload": decision.request.workload,
            "model_id": decision.request.model_id,
            "profile_characterized": bool(decision.profile and decision.profile.characterized),
            "reason": reason,
        }
        if not decision.admitted:
            self._rejection_reasons[reason] = self._rejection_reasons.get(reason, 0) + 1
        return decision

    def telemetry_snapshot(self) -> dict[str, object]:
        """Return read-only admission state; never samples or changes pressure."""
        with self._lock:
            last = self._last_snapshot
            active = self._active_lease
            profiles = [
                {
                    "workload": profile.workload,
                    "model_id": profile.model_id,
                    "characterized": profile.characterized,
                    "estimated_peak_bytes": profile.estimated_peak_bytes,
                    "safety_reserve_bytes": profile.safety_reserve_bytes,
                }
                for profile in self._profiles.values()
            ]
            return {
                "pressure_state": self._pressure.value,
                "wake_start_pending": bool(self._wake_startups),
                "last_sample_age_seconds": (
                    max(0.0, time.monotonic() - self._last_sample_monotonic)
                    if self._last_sample_monotonic is not None else None
                ),
                "last_sample": ({
                    "available_mib": last.available_mib,
                    "available_ratio": last.available_ratio,
                    "cpu_percent": last.cpu_percent,
                    "commit_charge_bytes": last.commit_charge_bytes,
                    "commit_limit_bytes": last.commit_limit_bytes,
                    "commit_headroom_bytes": last.commit_headroom_bytes,
                } if last is not None else None),
                "active_lease_count": int(active is not None and active.active),
                "active_leases": ([{
                    "lease_id": active.lease_id,
                    "workload": active.workload,
                    "model_id": active.model_id,
                    "active": active.active,
                }] if active is not None and active.active else []),
                "profiles": profiles,
                "admission_counts": dict(self._admission_counts),
                "rejection_reasons": dict(self._rejection_reasons),
                "last_admission": dict(self._last_admission) if self._last_admission else None,
            }

    def _release_lease(self, lease_id: str) -> None:
        with self._lock:
            if self._active_lease is not None and self._active_lease.lease_id == lease_id:
                self._active_lease = None

    @property
    def active_lease_count(self) -> int:
        with self._lock:
            return int(self._active_lease is not None and self._active_lease.active)

    def try_acquire_heavy_work(self, owner: str) -> tuple[bool, str]:
        """Fail closed for legacy callers that provide no model/profile identity."""
        return False, "explicit characterized model admission request required"

    def release_heavy_work(self, owner: str) -> None:
        # Kept as a compatibility no-op for callers being migrated to leases.
        log.debug("Ignoring legacy heavy-work release for %s; no owner token supplied", owner)

    @staticmethod
    def _severity(pressure: MemoryPressure) -> int:
        return list(MemoryPressure).index(pressure)

    @classmethod
    def _candidate(cls, available_mib: float) -> MemoryPressure:
        for pressure in (MemoryPressure.CRITICAL, MemoryPressure.HIGH, MemoryPressure.MODERATE):
            if available_mib < cls._ENTER_MIB[pressure]:
                return pressure
        return MemoryPressure.NORMAL

    def _has_recovery_headroom(self, available_mib: float) -> bool:
        if self._pressure == MemoryPressure.CRITICAL:
            return available_mib >= self._ENTER_MIB[MemoryPressure.HIGH] * 1.15
        if self._pressure == MemoryPressure.HIGH:
            return available_mib >= self._ENTER_MIB[MemoryPressure.MODERATE] * 1.15
        if self._pressure == MemoryPressure.MODERATE:
            return available_mib >= self._ENTER_MIB[MemoryPressure.MODERATE] * 1.15
        return True

    def _set_pressure(self, pressure: MemoryPressure, now: float) -> None:
        if pressure != self._pressure:
            log.warning("Resource pressure %s -> %s", self._pressure.value, pressure.value)
            self._pressure = pressure
            self._last_transition = now


_manager = ResourceManager()


def get_resource_manager() -> ResourceManager:
    return _manager
