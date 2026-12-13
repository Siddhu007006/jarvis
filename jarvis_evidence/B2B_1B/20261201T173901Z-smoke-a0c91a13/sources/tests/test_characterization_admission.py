"""Focused policy, exclusion, and revocation tests. No model is loaded."""

import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmarks.stt_characterization.run_smoke import SafetySampler, Watchdog
from core.isolated_worker.lifecycle import State
from core.resource_manager import (
    AdmissionRequest, CHARACTERIZATION_MAX_COMMIT, CharacterizationSample,
    MemoryPressure, ModelResourceProfile, ResourceManager, ResourceSnapshot,
)

GIB = 1 << 30
PAGE = 4096
SIG = "a" * 64
NOW = 100.0


def row(started=NOW, physical=6 * GIB, commit=8 * GIB, pressure=MemoryPressure.NORMAL):
    return CharacterizationSample(started, ResourceSnapshot(
        physical / (1 << 20), 0.5, 0.0, pressure, None, None, commit,
    ))


def baseline(**kwargs):
    return tuple(row(NOW - 10 + i / 4, **kwargs) for i in range(41))


class CharacterizationAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.manager = ResourceManager()

    def request(self, rows=None, cap=CHARACTERIZATION_MAX_COMMIT, fingerprint=SIG):
        with patch("core.resource_manager.time.monotonic", return_value=NOW):
            return self.manager.request_characterization(run_id="smoke", fingerprint=fingerprint,
                                                         max_commit_bytes=cap, page_size=PAGE,
                                                         baseline=rows if rows is not None else baseline())

    def test_dynamic_minimum_fluctuation_and_page_rounding(self):
        physical, commit = 5 * GIB, 4 * GIB + 12345
        rows = list(baseline(physical=physical, commit=commit))
        rows[10] = row(rows[10].started, physical + 20000, commit + 31)
        lease = self.request(tuple(rows)).lease
        self.assertEqual(lease.physical_floor, 3 * GIB + 20000)
        self.assertEqual(lease.commit_floor, 3 * GIB + 31)
        self.assertEqual(lease.budget, (GIB + 12345 - 31) // PAGE * PAGE)
        self.assertEqual(lease.deadline, NOW + 180)
        self.assertEqual(lease.work_deadline, NOW + 172)

    def test_admission_fails_closed(self):
        cases = (
            (baseline(physical=3 * GIB), "BLOCKED_INSUFFICIENT_HEADROOM"),
            (baseline(commit=3 * GIB), "BLOCKED_INSUFFICIENT_HEADROOM"),
            (baseline(pressure=MemoryPressure.MODERATE), "BLOCKED_INSUFFICIENT_HEADROOM"),
            (baseline(commit=None), "INVALID_SAFETY_SAMPLE"),
            (baseline()[::4], "STALE_SAFETY_SAMPLE"),
            (baseline()[:-8], "STALE_SAFETY_SAMPLE"),
        )
        for samples, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(self.request(samples).reason, reason)
        self.assertEqual(self.request(cap=CHARACTERIZATION_MAX_COMMIT + 1).reason,
                         "INVALID_CHARACTERIZATION_REQUEST")
        self.assertEqual(self.request(fingerprint="base").reason, "INVALID_CHARACTERIZATION_REQUEST")
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_provisional_and_ordinary_share_slot_without_profile_registration(self):
        req = AdmissionRequest("ordinary", "stt", "faster-whisper:base")
        with patch.object(self.manager, "sample", return_value=row().snapshot):
            self.assertIsNone(self.manager.request_admission(req).lease)
            lease = self.request().lease
            self.assertEqual(self.request().reason, "HEAVY_WORK_BUSY")
            self.assertIsNone(self.manager.request_admission(req).lease)
            self.assertEqual(self.manager.telemetry_snapshot()["profiles"], [])
            self.manager.register_model_profile(ModelResourceProfile("stt", req.model_id, 100, 100, "test"))
            self.assertIsNone(self.manager.request_admission(req).lease)
            self.assertTrue(lease.finish(cleanup_verified=True))
            ordinary = self.manager.request_admission(req).lease
            self.assertIsNotNone(ordinary)
            self.assertEqual(self.request().reason, "HEAVY_WORK_BUSY")
            ordinary.release()

    def test_binding_and_release_require_exact_fingerprint_cap_and_cleanup(self):
        lease = self.request().lease
        with patch("core.resource_manager.time.monotonic", return_value=NOW + 1):
            lease.attach(b"id")
            with self.assertRaises(RuntimeError):
                lease.attach(b"second")
            with self.assertRaises(RuntimeError):
                lease.bind(b"id", "b" * 64, lease.budget)
            with self.assertRaises(RuntimeError):
                lease.bind(b"id", SIG, lease.budget - PAGE)
            lease.bind(b"id", SIG, lease.budget)
            with self.assertRaises(RuntimeError):
                lease.bind(b"second", SIG, lease.budget)
        with self.assertRaises(RuntimeError):
            lease.release()
        self.assertFalse(lease.finish(cleanup_verified=False))
        self.assertFalse(lease.finish(cleanup_verified=True))
        self.assertEqual(self.manager.active_lease_count, 1)
        self.assertEqual(self.request().reason, "HEAVY_WORK_BUSY")
        lease.attest_cleanup(b"id")
        self.assertTrue(lease.finish(cleanup_verified=True))
        self.assertEqual(self.manager.active_lease_count, 0)

    def test_freshness_deadline_and_pressure_are_independent_gates(self):
        lease = self.request().lease
        self.assertEqual(lease.safety_failure(row(), NOW + 172), "LEASE_DEADLINE")
        self.assertEqual(lease.safety_failure(row(), NOW + 1), "STALE_SAFETY_SAMPLE")
        self.assertEqual(lease.safety_failure(row(commit=None), NOW), "INVALID_SAFETY_SAMPLE")
        self.assertEqual(lease.safety_failure(row(physical=2 * GIB), NOW), "PRESSURE_REVOKED")
        self.assertEqual(lease.safety_failure(row(commit=2 * GIB), NOW), "PRESSURE_REVOKED")
        self.assertIsNone(lease.safety_failure(row(), NOW))

    def test_watchdog_revokes_while_safety_sampler_is_blocked(self):
        entered, unblock, revoked = threading.Event(), threading.Event(), threading.Event()
        lease = self.request().lease
        # Use a real-time lease for the independent watchdog loop.
        lease.work_deadline = time.monotonic() + 10
        sampler = SafetySampler(self.manager)
        sampler.latest = row(time.monotonic() - 0.9)
        outcomes = []

        def query():
            entered.set()
            unblock.wait(4)
            return row(time.monotonic())

        def abort(reason):
            outcomes.append(reason)
            revoked.set()

        watcher = Watchdog(sampler, lease, SimpleNamespace(state=State.BUSY, abort=abort))
        with patch.object(self.manager, "characterization_sample", side_effect=query):
            sampler.thread.start()
            try:
                self.assertTrue(entered.wait(1))
                watcher.thread.start()
                self.assertTrue(revoked.wait(2))
                self.assertTrue(sampler.thread.is_alive())
                self.assertEqual(outcomes, ["STALE_SAFETY_SAMPLE"])
            finally:
                watcher.stop.set()
                sampler.stop.set()
                unblock.set()
                sampler.thread.join(1)
                if watcher.thread.ident:
                    watcher.thread.join(1)
