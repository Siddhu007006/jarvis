"""Saved runner for 1B focused tests, v1 regressions, and the gated real smoke."""

from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import traceback
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve()
EVIDENCE = ROOT / "jarvis_evidence" / "B2B_1B"
sys.path.insert(0, str(ROOT))

from core.isolated_worker import containment as native


def _allocation_probe():
    dll = C.WinDLL("kernel32", use_last_error=True)
    alloc, free = dll.VirtualAlloc, dll.VirtualFree
    alloc.argtypes, alloc.restype = [W.LPVOID, C.c_size_t, W.DWORD, W.DWORD], W.LPVOID
    free.argtypes, free.restype = [W.LPVOID, C.c_size_t, W.DWORD], W.BOOL
    outcomes = []
    for amount in (1 << 20, 65 << 20):
        C.set_last_error(0)
        ptr = alloc(None, amount, 0x3000, 4)
        error = C.get_last_error()
        outcomes.append({"requested_bytes": amount, "allocated": bool(ptr), "win32": error,
                         "freed": bool(free(ptr, 0, 0x8000)) if ptr else None})
    print(json.dumps(outcomes), flush=True)
    return 0


if __name__ == "__main__" and sys.argv[1:2] == ["--alloc-probe"]:
    raise SystemExit(_allocation_probe())

from core.isolated_worker import lifecycle as life
from core.isolated_worker import whisper_characterization as whisper
from core.resource_manager import CHARACTERIZATION_MAX_COMMIT, ResourceManager, get_resource_manager
from core.telemetry import ResourceTelemetry
from system.single_instance import MUTEX_NAME

SOURCES = (
    "core/resource_manager.py", "core/isolated_worker/containment.py",
    "core/isolated_worker/protocol.py", "core/isolated_worker/lifecycle.py",
    "core/isolated_worker/worker.py", "core/isolated_worker/whisper_characterization.py",
    "tests/test_characterization_admission.py", "tests/test_whisper_characterization_worker.py",
    "benchmarks/stt_characterization/run_smoke.py", "benchmarks/stt_characterization/fixture_pcm.b64",
    "docs/B2B_CHECKPOINT_1B.md",
)


class Blocked(RuntimeError):
    pass


@contextmanager
def exclusive_smoke():
    api = native.Native()
    create = api.dll.CreateMutexW
    create.argtypes, create.restype = [W.LPVOID, W.BOOL, W.LPCWSTR], W.HANDLE
    handle, err = api.raw("CreateMutexW", None, False, MUTEX_NAME)
    if not handle:
        raise Blocked(f"BLOCKED_MUTEX_UNAVAILABLE: Win32 {err}")
    with native.Handle(api, handle):
        if err == 183:
            raise Blocked("BLOCKED_JARVIS_MUTEX_BUSY")
        yield


class SafetySampler:
    def __init__(self, manager):
        self.manager, self.stop = manager, threading.Event()
        self.latest = None
        self.history = deque(maxlen=64)
        self.error = None
        self.thread = threading.Thread(target=self._sample, name="mk37-1b-safety-sampler", daemon=True)

    def _sample(self):
        while not self.stop.is_set():
            try:
                value = self.manager.characterization_sample()
                self.history.append(value)
                self.latest = value
            except Exception as exc:
                self.error = type(exc).__name__
                return
            self.stop.wait(0.25)

    def baseline(self):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            samples = tuple(self.history.copy())
            if samples and samples[-1].started - samples[0].started >= 10:
                return samples
            if self.error:
                break
            self.stop.wait(0.05)
        raise Blocked("STALE_SAFETY_SAMPLE: pre-run baseline unavailable")


class Watchdog:
    """Independent clock loop. Never calls a system telemetry collector."""

    def __init__(self, sampler, lease, worker):
        self.sampler, self.lease, self.worker = sampler, lease, worker
        self.stop = threading.Event()
        self.reason = None
        self.revoked_at = None
        self.thread = threading.Thread(target=self._watch, name="mk37-1b-watchdog", daemon=True)

    def _watch(self):
        while not self.stop.is_set():
            if self.worker.state is life.State.STOPPED:
                return
            if self.check() is not None:
                return
            self.stop.wait(0.025)

    def check(self):
        reason = ("INVALID_SAFETY_SAMPLE" if self.sampler.error else
                  self.lease.safety_failure(self.sampler.latest, time.monotonic()))
        if reason is not None:
            self.reason, self.revoked_at = reason, time.monotonic()
            self.worker.abort(reason)
        return reason


class Observations:
    def __init__(self):
        self.worker = None
        self.rows = deque(maxlen=220)
        self.stop = threading.Event()
        self.phase = "baseline"
        self.error = None
        self.thread = threading.Thread(target=self._sample, name="mk37-1b-evidence-sampler", daemon=True)

    def _sample(self):
        collector = None
        try:
            collector = ResourceTelemetry()
            while not self.stop.is_set():
                worker = self.worker
                collector.jarvis_pid = worker.launcher_pid if worker else None
                phase = self.phase
                started = time.monotonic()
                row = collector.sample()
                process = row.get("jarvis")
                if process and any(p.get("private_bytes") is None for p in process.get("processes", [])):
                    process["private_bytes"] = None
                self.rows.append({"phase": phase, "monotonic": started, "sample": row})
                self.stop.wait(1)
        except Exception as exc:
            self.error = type(exc).__name__
        finally:
            if collector is not None:
                collector.close()


def summarize(sampler):
    rows = tuple(sampler.history.copy())
    return [{"monotonic": s.started, "available_bytes": int(s.snapshot.available_mib * (1 << 20)),
             "commit_headroom_bytes": s.snapshot.commit_headroom_bytes,
             "pressure": s.snapshot.pressure.value} for s in rows]


def smoke(result, observations):
    """Run one trial. Cleanup still runs when the execution budget expires."""
    with exclusive_smoke():
        manager = get_resource_manager()
        snapshot = whisper.cache_snapshot()
        contract, before_ids = whisper.requested(snapshot)
        requested = whisper.digest(contract)
        whisper.fixture_pcm()
        result.update(request={"fingerprint": requested, "data": contract, "asset_identities": before_ids},
                      snapshot_path=str(snapshot))
        sampler = SafetySampler(manager)
        sampler.thread.start()
        worker = lease = watchdog = None
        trial_error = None
        try:
            baseline = sampler.baseline()
            result["baseline"] = summarize(sampler)
            page_size = __import__("mmap").PAGESIZE
            decision = manager.request_characterization(
                run_id=result["run_id"], fingerprint=requested, max_commit_bytes=CHARACTERIZATION_MAX_COMMIT,
                page_size=page_size, baseline=baseline,
            )
            lease = decision.lease
            result["admission"] = {"reason": decision.reason, "max_commit_bytes": CHARACTERIZATION_MAX_COMMIT,
                                   "page_size": page_size}
            if lease is None:
                raise Blocked(decision.reason)
            result["admission"].update(lease_id=lease.lease_id, cap_bytes=lease.budget,
                                       physical_floor_bytes=lease.physical_floor,
                                       commit_floor_bytes=lease.commit_floor,
                                       work_deadline=lease.work_deadline, deadline=lease.deadline)
            worker = life.IsolatedWorker(characterization=lease)
            observations.worker = worker
            watchdog = Watchdog(sampler, lease, worker)
            watchdog.thread.start()
            if watchdog.check():
                raise Blocked(watchdog.reason)
            observations.phase = "bootstrap"
            worker.start()
            if watchdog.check():
                raise Blocked(watchdog.reason)
            observations.phase = "load"
            result["load_started_monotonic"] = time.monotonic()
            loaded = result["load"] = worker.load_model(snapshot, requested)
            effective = loaded["effective"]
            observed = whisper.digest({"schema": "mk37-b2b-1b-observed-v1",
                                       "requested": requested, "effective": effective})
            if (loaded["observed"] != observed or effective["device"] != "cpu"
                    or effective["compute_type"] not in ("int8", "int8_float32")
                    or effective["num_workers"] != 1 or effective["sampling_rate"] != 16000):
                raise whisper.CharacterizationError("RUNTIME_UNSUPPORTED")
            if watchdog.check():
                raise Blocked(watchdog.reason)
            observations.phase = "decode"
            result["decode_started_monotonic"] = time.monotonic()
            decoded = result["decode"] = worker.transcribe_fixture(whisper.FIXTURE_SHA256)
            normal = " ".join(re.findall(r"[a-z0-9]+", decoded["text"].casefold()))
            result["normalized_fixture_match"] = normal == whisper.EXPECTED_PHRASE
            if not result["normalized_fixture_match"]:
                raise whisper.CharacterizationError("SYNTHETIC_PHRASE_MISMATCH")
        except (Exception, KeyboardInterrupt) as exc:
            trial_error = exc
            if isinstance(exc, KeyboardInterrupt) and worker is not None:
                worker.abort("CANCELLED")
        finally:
            observations.phase = "cleanup"
            verified = worker is None or worker.stop()
            if watchdog:
                watchdog.stop.set()
                watchdog.thread.join(0.5)
                result["revocation"] = {"reason": watchdog.reason, "monotonic": watchdog.revoked_at}
            sampler.stop.set()
            sampler.thread.join(0.5)
            if worker:
                result["worker"] = worker.snapshot()
            verified = (verified and not sampler.thread.is_alive()
                        and (watchdog is None or not watchdog.thread.is_alive()))
            result["required_cleanup_verified"] = verified
            if lease:
                result["lease_released"] = lease.finish(cleanup_verified=verified)
                result["active_leases_after"] = manager.active_lease_count
                result["lease_finished_monotonic"] = time.monotonic()
            observations.phase = "post_exit"
        if not verified:
            raise whisper.CharacterizationError("CLEANUP_UNVERIFIED") from trial_error
        if worker and result["worker"]["characterization_identity"]:
            contract_after, after_ids = whisper.requested(snapshot)
            match = (contract, before_ids) == (contract_after, after_ids)
            result["post_execution_assets"] = {"fingerprint": whisper.digest(contract_after),
                                               "asset_identities": after_ids, "unchanged": match}
            if not match:
                raise whisper.CharacterizationError("ASSET_MISMATCH") from trial_error
        if lease and result["lease_finished_monotonic"] > lease.deadline:
            raise whisper.CharacterizationError("LEASE_DEADLINE") from trial_error
        if watchdog and watchdog.reason:
            raise whisper.CharacterizationError(watchdog.reason) from trial_error
        if trial_error is not None:
            raise trial_error
        observations.stop.wait(1.3)


def test_report(suite):
    report = unittest.TextTestRunner(verbosity=2).run(suite)
    counts = {"run": report.testsRun, "errors": len(report.errors),
              "failures": len(report.failures), "skipped": len(report.skipped)}
    return counts, report.wasSuccessful() and not report.skipped


def regress(result):
    sys.path.insert(0, str(ROOT / "benchmarks" / "isolated_worker_acceptance"))
    import run_acceptance as accepted

    cases = (
        ("A2", lambda: accepted.exercise("primary")),
        ("A3", lambda: {"launch": accepted.exercise("fallback"), "faults": accepted.fault_cases((
            ("AssignProcessToJobObject", True), ("IsProcessInJob", True),
            ("ResumeThread", True), ("CreateProcessW", False)))}),
        ("A4", accepted.a4), ("A5", accepted.a5), ("A6", accepted.a6),
        ("A7", lambda: accepted.test_report(unittest.defaultTestLoader.loadTestsFromTestCase(
            accepted.lifecycle_tests.LifecycleTests))),
        ("A8", accepted.a8), ("A9", accepted.a9), ("A10", accepted.a10), ("A11", accepted.a11),
    )
    result["cases"] = {label: accepted._case(label, operation) for label, operation in cases}
    return all(case["classification"] == "PASS" for case in result["cases"].values())


class Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
        return len(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()


def output_dir(mode):
    def check(path):
        if path.exists() and (not path.is_dir() or path.lstat().st_file_attributes & 0x400):
            raise Blocked("redirected evidence directory")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + mode + "-" + uuid4().hex[:8]
    check(EVIDENCE.parent)
    check(EVIDENCE)
    destination = EVIDENCE / run_id
    destination.mkdir(exist_ok=False)
    return destination


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("focused", "regression", "smoke"), required=True)
    parser.add_argument("--confirm-jarvis-stopped", action="store_true")
    args = parser.parse_args()
    if os.name != "nt" or ROOT / ".venv" / "Scripts" / "python.exe" != Path(sys.executable):
        raise Blocked("use the Windows project venv")
    if args.mode == "smoke" and not args.confirm_jarvis_stopped:
        raise Blocked("the real smoke requires an explicit stopped-Jarvis precondition")
    output = output_dir(args.mode)
    result = {"run_id": output.name, "mode": args.mode, "executable": sys.executable,
              "python": sys.version, "windows": sys.getwindowsversion().build,
              "argv": [sys.executable, "-I", "-B", str(SCRIPT), *sys.argv[1:]], "cwd": os.getcwd()}
    before = {}
    for name in SOURCES:
        content = (ROOT / name).read_bytes()
        before[name] = hashlib.sha256(content).hexdigest()
        copy = output / "sources" / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(content)
    save_json(output / "source-manifest.json", {"before": before, "after": None})
    with (output / "stdout.txt").open("w", encoding="utf-8") as out, \
            (output / "stderr.txt").open("w", encoding="utf-8") as err, \
            redirect_stdout(Tee(sys.stdout, out)), redirect_stderr(Tee(sys.stderr, err)):
        print(f"Evidence: {output}", flush=True)
        try:
            if args.mode == "focused":
                patterns = ("test_characterization_admission.py", "test_whisper_characterization_worker.py",
                            "test_resource_admission.py", "test_isolated_worker_*.py")
                # Discover each group with its own loader and only these explicit patterns.
                result["tests"], ok = test_report(unittest.TestSuite(
                    unittest.TestLoader().discover(str(ROOT / "tests"), pattern=pattern)
                    for pattern in patterns))
            elif args.mode == "regression":
                ok = regress(result)
            else:
                observations = Observations()
                observations.thread.start()
                try:
                    smoke(result, observations)
                    ok = True
                finally:
                    observations.stop.set()
                    observations.thread.join(0.5)
                    rows = tuple(observations.rows.copy())
                    with (output / "samples.jsonl").open("w", encoding="utf-8") as stream:
                        for row in rows:
                            stream.write(json.dumps(row, ensure_ascii=True, allow_nan=False) + "\n")
                    result["observation"] = {"samples": len(rows), "error": observations.error,
                                             "collector_joined": not observations.thread.is_alive()}
                if observations.error or observations.thread.is_alive() or not rows:
                    raise whisper.CharacterizationError("EVIDENCE_INCOMPLETE")
            result["classification"] = "PASS" if ok else "FAIL"
            code = 0 if ok else 1
        except Blocked as exc:
            result.update(classification="BLOCKED", reason=str(exc))
            code = 2
        except KeyboardInterrupt:
            result.update(classification="FAIL", reason="CANCELLED")
            code = 130
        except Exception as exc:
            result.update(classification="FAIL", reason=f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
            code = 1
        after = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES}
        if after != before:
            result.update(classification="FAIL", reason="SOURCE_HASH_CHANGED")
            code = 1
        result["exit_code"] = code
        save_json(output / "source-manifest.json", {"before": before, "after": after})
        save_json(output / "results.json", result)
        print(f"{result['classification']}: {result.get('reason', args.mode)}", flush=True)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
