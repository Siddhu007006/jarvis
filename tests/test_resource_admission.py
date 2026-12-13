from __future__ import annotations

from dataclasses import replace
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.resource_manager import (
    AdmissionRequest,
    MemoryPressure,
    ModelResourceProfile,
    ResourceManager,
    ResourceSnapshot,
)


class ResourceAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.manager = ResourceManager()
        self.snapshot = ResourceSnapshot(
            4096, 0.5, 10.0, MemoryPressure.NORMAL,
            commit_charge_bytes=1_000, commit_limit_bytes=100_000,
            commit_headroom_bytes=99_000,
        )
        self.manager.sample = lambda: self.snapshot
        self.request = AdmissionRequest("task-1", "stt", "faster-whisper:base")

    def test_compact_avatar_has_separate_startup_and_resident_headroom_checks(self):
        self.snapshot = ResourceSnapshot(1500, .1, 10., MemoryPressure.HIGH, commit_headroom_bytes=1600 * 2**20)
        decision = self.manager.request_compact_avatar_start("avatar")
        self.assertTrue(decision.admitted)
        self.assertFalse(self.manager.request_compact_avatar_start("second-avatar").admitted)
        self.assertEqual(self.manager.active_lease_count, 1)
        decision.lease.release()
        self.assertEqual(self.manager.active_lease_count, 0)

        for snapshot, reason in (
            (replace(self.snapshot, available_mib=1471.), "physical headroom"),
            (replace(self.snapshot, commit_headroom_bytes=1535 * 2**20), "system commit headroom"),
            (replace(self.snapshot, commit_headroom_bytes=None), "could not measure"),
            (replace(self.snapshot, pressure=MemoryPressure.CRITICAL), "critical"),
        ):
            with self.subTest(reason=reason):
                self.snapshot = snapshot
                decision = self.manager.request_compact_avatar_start("avatar")
                self.assertFalse(decision.admitted)
                self.assertIn(reason, decision.reason)
        resident = ResourceSnapshot(900., .06, 10., MemoryPressure.HIGH, commit_headroom_bytes=820 * 2**20)
        self.assertIsNone(self.manager.compact_avatar_block(resident, startup=False))
        self.assertIn("system commit headroom", self.manager.compact_avatar_block(
            replace(resident, commit_headroom_bytes=700 * 2**20), startup=False,
        ))

    def profile(self, peak=1000, reserve=500):
        self.manager.register_model_profile(ModelResourceProfile(
            "stt", "faster-whisper:base", peak, reserve, "test-fixture",
        ))

    def test_wake_startup_coordinates_new_heavy_work_without_revoking_existing_work(self):
        self.profile()
        existing = self.manager.request_admission(self.request)
        self.assertTrue(existing.admitted)
        first = self.manager.reserve_wake_startup()
        second = self.manager.reserve_wake_startup()
        self.assertEqual(self.manager.active_lease_count, 1)
        existing.lease.release()
        blocked = self.manager.request_admission(self.request)
        self.assertFalse(blocked.admitted)
        self.assertIn("wake-word", blocked.reason)
        self.snapshot = replace(self.snapshot, commit_headroom_bytes=4 * 2**30)
        self.assertIn("wake-word", self.manager.request_compact_avatar_start("avatar").reason)
        first.release()
        first.release()
        self.assertTrue(self.manager.wake_start_pending)
        second.release()
        self.assertFalse(self.manager.wake_start_pending)
        admitted = self.manager.request_admission(self.request)
        self.assertTrue(admitted.admitted)
        admitted.lease.release()

    def test_pressure_recovery_preserves_existing_thresholds_and_cooldown(self):
        manager = ResourceManager()
        readings = (
            (100, 3200, MemoryPressure.NORMAL),
            (101, 1100, MemoryPressure.HIGH),
            (150, 3600, MemoryPressure.HIGH),
            (200, 1850, MemoryPressure.HIGH),
            (201, 3533, MemoryPressure.NORMAL),
            (202, 767, MemoryPressure.CRITICAL),
            (300, 1766, MemoryPressure.CRITICAL),
            (301, 1767, MemoryPressure.MODERATE),
        )
        with (
            patch("core.resource_manager.psutil.virtual_memory") as memory,
            patch("core.resource_manager.psutil.cpu_percent", return_value=0.),
            patch("core.resource_manager.read_system_commit_metrics", return_value=(1, 5)),
            patch("core.resource_manager.time.monotonic") as clock,
        ):
            for seconds, available, expected in readings:
                clock.return_value = seconds
                memory.return_value = SimpleNamespace(available=available * 2**20, total=16 * 2**30)
                self.assertEqual(manager.sample().pressure, expected)

    def test_uncharacterized_or_missing_profile_fails_closed(self):
        decision = self.manager.request_admission(self.request)
        self.assertFalse(decision.admitted)
        self.assertEqual(decision.reason, "model resource profile is uncharacterized")
        self.assertEqual(self.manager.active_lease_count, 0)
        self.manager.register_model_profile(ModelResourceProfile(
            "stt", "faster-whisper:base", estimated_peak_bytes=1000,
            safety_reserve_bytes=500,
        ))
        self.assertFalse(self.manager.request_admission(self.request).admitted)
        self.manager.register_model_profile(ModelResourceProfile(
            "stt", "unmeasured", 1000, 500,
        ))
        self.assertFalse(self.manager.request_admission(
            AdmissionRequest("task-2", "stt", "unmeasured")
        ).admitted)

    def test_insufficient_physical_headroom_denies_even_under_moderate_pressure(self):
        self.profile(peak=3 * 1024 * 1024, reserve=512 * 1024)
        self.snapshot = ResourceSnapshot(
            2, 0.0002, 5.0, MemoryPressure.MODERATE,
            commit_charge_bytes=0, commit_limit_bytes=10_000_000,
            commit_headroom_bytes=10_000_000,
        )
        decision = self.manager.request_admission(self.request)
        self.assertFalse(decision.admitted)
        self.assertIn("physical memory", decision.reason)

    def test_commit_headroom_independently_denies_admission(self):
        self.profile(peak=1000, reserve=500)
        self.snapshot = ResourceSnapshot(
            4096, .5, 0, MemoryPressure.NORMAL,
            commit_charge_bytes=9500, commit_limit_bytes=10000,
            commit_headroom_bytes=500,
        )
        decision = self.manager.request_admission(self.request)
        self.assertFalse(decision.admitted)
        self.assertIn("commit headroom", decision.reason)

    def test_unknown_commit_headroom_fails_closed(self):
        self.profile()
        self.snapshot = ResourceSnapshot(4096, .5, 0, MemoryPressure.NORMAL)
        decision = self.manager.request_admission(self.request)
        self.assertFalse(decision.admitted)
        self.assertIn("commit headroom is unavailable", decision.reason)

    def test_moderate_pressure_can_only_admit_explicitly_profiled_safe_work(self):
        self.profile(peak=1000, reserve=500)
        self.snapshot = ResourceSnapshot(
            4096, .5, 0, MemoryPressure.MODERATE,
            commit_charge_bytes=1000, commit_limit_bytes=10000,
            commit_headroom_bytes=9000,
        )
        decision = self.manager.request_admission(self.request)
        self.assertTrue(decision.admitted, decision.reason)
        self.assertEqual(decision.required_headroom_bytes, 1500)
        decision.lease.release()
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_high_and_critical_pressure_deny_even_with_a_profile(self):
        self.profile()
        for pressure in (MemoryPressure.HIGH, MemoryPressure.CRITICAL):
            self.snapshot = ResourceSnapshot(
                4096, .5, 0, pressure, 0, 10000, 10000,
            )
            decision = self.manager.request_admission(self.request)
            self.assertFalse(decision.admitted)
            self.assertIn(pressure.value, decision.reason)

    def test_only_one_heavy_lease_and_duplicate_task_are_rejected(self):
        self.profile()
        first = self.manager.request_admission(self.request)
        duplicate = self.manager.request_admission(self.request)
        other = self.manager.request_admission(AdmissionRequest("task-2", "stt", "faster-whisper:base"))
        self.assertTrue(first.admitted)
        self.assertFalse(duplicate.admitted)
        self.assertIn("duplicate task", duplicate.reason)
        self.assertFalse(other.admitted)
        self.assertEqual(self.manager.active_lease_count, 1)
        first.lease.release()
        first.lease.release()
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_context_manager_releases_lease_after_failure(self):
        self.profile()
        decision = self.manager.request_admission(self.request)
        with self.assertRaisesRegex(RuntimeError, "load failed"):
            with decision.lease:
                raise RuntimeError("load failed")
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_legacy_unprofiled_admission_api_fails_closed(self):
        admitted, reason = self.manager.try_acquire_heavy_work("vision")
        self.assertFalse(admitted)
        self.assertIn("explicit characterized", reason)


if __name__ == "__main__":
    unittest.main()

