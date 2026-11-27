"""Resource-aware admission control for optional local Jarvis workloads.

This module intentionally never manipulates other applications.  It observes
local pressure and admits or defers Jarvis-owned expensive work (STT/vision).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from enum import Enum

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


class ResourceManager:
    """Applies hysteresis and a cooldown to model admission decisions."""

    # Enter thresholds; recovery uses the next lower threshold plus 15%.
    _ENTER_MIB = {
        MemoryPressure.CRITICAL: 768,
        MemoryPressure.HIGH: 1536,
        MemoryPressure.MODERATE: 3072,
    }

    def __init__(self, cooldown_seconds: float = 60.0) -> None:
        self._cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        self._pressure = MemoryPressure.NORMAL
        self._last_transition = 0.0
        self._heavy_owner: str | None = None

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
        return ResourceSnapshot(available_mib, memory.available / memory.total,
                                psutil.cpu_percent(interval=None), pressure)

    def try_acquire_heavy_work(self, owner: str) -> tuple[bool, str]:
        """Serialize local-model work without terminating or pausing anything."""
        snapshot = self.sample()
        with self._lock:
            if snapshot.pressure in (MemoryPressure.HIGH, MemoryPressure.CRITICAL):
                return False, f"deferred under {snapshot.pressure.value} memory pressure"
            if self._heavy_owner and self._heavy_owner != owner:
                return False, f"busy with {self._heavy_owner}"
            self._heavy_owner = owner
            return True, "admitted"

    def release_heavy_work(self, owner: str) -> None:
        with self._lock:
            if self._heavy_owner == owner:
                self._heavy_owner = None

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
