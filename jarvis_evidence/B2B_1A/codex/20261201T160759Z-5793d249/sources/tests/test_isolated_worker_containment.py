"""Focused native launch and ownership tests for Checkpoint 1A."""

import ctypes
import os
import sys
import time
import unittest

from core.isolated_worker import containment as native
from core.isolated_worker.lifecycle import IsolatedWorker, State


class TraceNative(native.Native):
    """Capture API results without logging arguments or inherited data."""

    observed = frozenset({
        "CreateJobObjectW", "SetInformationJobObject", "QueryInformationJobObject",
        "InitializeProcThreadAttributeList", "UpdateProcThreadAttribute", "CreateProcessW",
        "AssignProcessToJobObject", "IsProcessInJob", "ResumeThread",
        "TerminateProcess", "CancelSynchronousIo",
    })

    def __init__(self, fault=None, *, retain_root=False):
        super().__init__()
        self.fault = fault
        self.trace = []
        self.roots = []
        self.retain_root = retain_root

    def raw(self, name, *args):
        if self.fault and name == self.fault:
            result = (0xffffffff if name == "ResumeThread" else 0, 87)
        else:
            result = super().raw(name, *args)
        if name in self.observed:
            success = result[0] == 1 if name == "ResumeThread" else bool(result[0])
            self.trace.append({"api": name, "ok": success, "win32": result[1],
                               "injected": name == self.fault})
        if name == "CreateProcessW" and result[0] and self.retain_root:
            info = ctypes.cast(args[-1], ctypes.POINTER(native.ProcessInfo)).contents
            self.roots.append(native.Process.open(self, info.pid))
        return result

    def close_roots(self):
        for process in self.roots:
            process.handle.close()
        self.roots.clear()


@unittest.skipUnless(os.name == "nt", "requires native Windows process APIs")
class ContainmentTests(unittest.TestCase):
    def test_primary_and_independently_selected_fallback(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                api = TraceNative()
                worker = IsolatedWorker(_api=api, _test_fallback=fallback)
                try:
                    worker.start()
                    proof = worker.inspect_job()
                    self.assertEqual(proof["job_flags"], native.KILL_ON_CLOSE)
                    self.assertTrue(all(p["alive"] and p["is_member"] for p in proof["processes"]))
                    self.assertEqual(worker.request("synthetic"), "synthetic")
                    assignments = [entry for entry in api.trace if entry["api"] == "AssignProcessToJobObject"]
                    self.assertEqual(len(assignments), int(fallback))
                finally:
                    self.assertTrue(worker.stop(), worker.snapshot())

    def test_native_failures_release_owned_processes_and_never_fall_back(self):
        stages = (
            ("CreateJobObjectW", False), ("SetInformationJobObject", False),
            ("CreateProcessW", False), ("IsProcessInJob", False), ("ResumeThread", False),
            ("AssignProcessToJobObject", True), ("IsProcessInJob", True), ("ResumeThread", True),
        )
        for stage, fallback in stages:
            with self.subTest(stage=stage, fallback=fallback):
                api = TraceNative(stage, retain_root=True)
                worker = IsolatedWorker(_api=api, _test_fallback=fallback)
                try:
                    with self.assertRaises(native.NativeError) as caught:
                        worker.start()
                    self.assertEqual(caught.exception.api, stage)
                    self.assertTrue(worker.join(5), worker.snapshot())
                    self.assertIs(worker.state, State.FAILED)
                    self.assertTrue(all(root.ended() for root in api.roots))
                    calls = [entry["api"] for entry in api.trace]
                    self.assertEqual("AssignProcessToJobObject" in calls, fallback)
                    self.assertEqual("ResumeThread" in calls, stage == "ResumeThread")
                finally:
                    worker.stop()
                    api.close_roots()
