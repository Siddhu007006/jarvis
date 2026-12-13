"""Saved Checkpoint 1A Windows acceptance and reproducibility harness."""

from __future__ import annotations

import argparse
import ctypes as C
from ctypes import wintypes as W
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from core.isolated_worker import containment as native
from core.isolated_worker import lifecycle as life
from core.isolated_worker import protocol as wire
import test_isolated_worker_containment as containment_tests
import test_isolated_worker_lifecycle as lifecycle_tests
import test_isolated_worker_protocol as protocol_tests

SOURCES = (
    "core/isolated_worker/__init__.py", "core/isolated_worker/containment.py",
    "core/isolated_worker/lifecycle.py", "core/isolated_worker/protocol.py",
    "core/isolated_worker/worker.py", "tests/test_isolated_worker_containment.py",
    "tests/test_isolated_worker_lifecycle.py", "tests/test_isolated_worker_protocol.py",
    "benchmarks/isolated_worker_acceptance/run_acceptance.py", "docs/B2B_CHECKPOINT_1A.md",
)
MODULES = (containment_tests, lifecycle_tests, protocol_tests)
HEAD = "0a50a7190935f73447c1b46bc03173501e92e429"
BRANCH = "codex/mk37-phase0-audit"
EVIDENCE = ROOT / "jarvis_evidence" / "B2B_1A"
OBSERVATION_S = 5


class Blocked(RuntimeError):
    pass


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def scratch_json(path, data):
    partial = path.with_suffix(".partial")
    save_json(partial, data)
    partial.replace(path)


def read_record(path, timeout=6):
    deadline = time.monotonic() + timeout
    while not path.is_file():
        error_path = path.with_name("error.json")
        if error_path.is_file():
            raise AssertionError(error_path.read_text(encoding="utf-8"))
        if time.monotonic() >= deadline:
            diagnostics = path.with_name(path.stem + "-stderr.txt")
            if diagnostics.is_file():
                with diagnostics.open("r", encoding="utf-8", errors="replace") as stream:
                    print(stream.read(8192), file=sys.stderr, flush=True)
            raise TimeoutError(f"synthetic readiness record {path.name} unavailable")
        time.sleep(0.025)
    return json.loads(path.read_text(encoding="utf-8"))


def hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES}


def git(*args):
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    call = subprocess.run(["git", *args], cwd=ROOT, env=env, check=True, timeout=10,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
    return call.stdout.splitlines()


def git_state():
    return {
        "head": git("rev-parse", "HEAD")[0],
        "branch": git("branch", "--show-current")[0],
        "index": git("ls-files", "--stage"),
        "status": git("status", "--porcelain=v1", "--untracked-files=all"),
        "refs": git("for-each-ref", "--format=%(refname) %(objectname)"),
    }


def require(test, message):
    if not test:
        raise AssertionError(message)


def test_report(items):
    output = io.StringIO()
    result = unittest.TextTestRunner(stream=output, verbosity=2).run(unittest.TestSuite(items))
    report = {"run": result.testsRun, "failures": len(result.failures),
              "errors": len(result.errors), "skipped": len(result.skipped), "output": output.getvalue()}
    print(report["output"], end="", flush=True)
    require(result.wasSuccessful() and not result.skipped, "focused test or acceptance subcase failed")
    return report


def _environment():
    api = native.Native()
    process = native.Process.open(api, os.getpid())
    token = W.HANDLE()
    advapi = C.WinDLL("advapi32", use_last_error=True)
    advapi.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
    advapi.OpenProcessToken.restype = W.BOOL
    advapi.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, W.LPVOID, W.DWORD, C.POINTER(W.DWORD)]
    advapi.GetTokenInformation.restype = W.BOOL
    advapi.GetSidSubAuthorityCount.argtypes = [W.LPVOID]
    advapi.GetSidSubAuthorityCount.restype = C.POINTER(C.c_ubyte)
    advapi.GetSidSubAuthority.argtypes = [W.LPVOID, W.DWORD]
    advapi.GetSidSubAuthority.restype = C.POINTER(W.DWORD)
    try:
        data = {**process.identity(), "parent_pid": api.parent_pid(process.pid),
                "in_ambient_job": api.is_member(process.handle.value, None)}
        try:
            data["ambient_job_inventory"] = api.members(None)
        except native.NativeError as exc:
            data["ambient_job_query_error"] = exc.code
        if not advapi.OpenProcessToken(process.handle.value, 8, C.byref(token)):
            data["token_query_error"] = C.get_last_error()
            return data
        size, elevated = W.DWORD(), W.DWORD()
        if advapi.GetTokenInformation(token, 20, C.byref(elevated), C.sizeof(elevated), C.byref(size)):
            data["elevated"] = bool(elevated.value)
        else:
            data["elevation_error"] = C.get_last_error()
        advapi.GetTokenInformation(token, 25, None, 0, C.byref(size))
        if size.value:
            buf = C.create_string_buffer(size.value)
            if advapi.GetTokenInformation(token, 25, buf, len(buf), C.byref(size)):
                sid = C.c_void_p.from_buffer(buf).value
                count = advapi.GetSidSubAuthorityCount(sid)[0]
                data["integrity_rid"] = int(advapi.GetSidSubAuthority(sid, count - 1)[0])
            else:
                data["integrity_error"] = C.get_last_error()
        else:
            data["integrity_error"] = C.get_last_error()
        return data
    finally:
        if token.value:
            api.checked("CloseHandle", token.value)
        process.handle.close()


def a1():
    context = _environment()
    if "elevated" not in context or "integrity_rid" not in context:
        raise Blocked(f"process token inspection failed: {context}")
    return {**context, "route": worker_info(life.IsolatedWorker()),
            "job_list_api_export_present": hasattr(native.Native().dll, "UpdateProcThreadAttribute")}


def worker_info(worker):
    return {"executable": worker.executable, "base_executable": worker.base_executable,
            "argv_before_handle_list": list(worker.argv), "cwd": str(worker.directory),
            "native_command_line": worker._job.command if worker._job else None}


def cleanup(worker, force=False):
    require(worker.stop(_test_force=force), f"worker cleanup failed: {worker.snapshot()}")
    result = worker.snapshot()
    require(result["cleanup_verified"] and result["io_threads_alive"] == 0, "cleanup not verified")
    return result


def exercise(mode):
    api = containment_tests.TraceNative()
    worker = life.IsolatedWorker(_api=api, _test_fallback=mode == "fallback")
    try:
        worker.start()
        topology = worker.inspect_job()
        require(topology["job_flags"] == native.KILL_ON_CLOSE, "unexpected job flags")
        require(topology["assigned"] == topology["returned"] and
                all(p["alive"] and p["is_member"] for p in topology["processes"]),
                "live exact-job inventory incomplete")
        require(worker.request("MK37 synthetic echo") == "MK37 synthetic echo", "protocol echo mismatch")
        worker.ping()
    finally:
        stopped = cleanup(worker)
    return {"topology": topology, "launch": worker_info(worker), "apis": api.trace, "cleanup": stopped}


def fault_cases(stages):
    records = []
    for site, fallback in stages:
        api = containment_tests.TraceNative(site, retain_root=True)
        worker = life.IsolatedWorker(_api=api, _test_fallback=fallback)
        try:
            try:
                worker.start()
            except native.NativeError as exc:
                require(exc.api == site and exc.code == 87, "wrong failing API or error")
            else:
                raise AssertionError("injected launch failure reported READY")
            after = cleanup(worker)
            require(after["state"] == "FAILED" and all(p.ended() for p in api.roots),
                    "failed launch process not reaped")
            require(sum(e["api"] == "AssignProcessToJobObject" for e in api.trace) == int(fallback),
                    "unexpected fallback selection")
            require(not any(e["api"] == "ResumeThread" and e["ok"] for e in api.trace),
                    "failed containment resumed")
            records.append({"apis": api.trace, "mode": "fallback" if fallback else "primary",
                            "stage": site, "cleanup": after, "retained_roots": [
                                {"pid": p.pid, "exit_code": p.exit_code()} for p in api.roots]})
        finally:
            worker.stop()
            api.close_roots()
    return records


def tree(directory, *, api=None, sentinel=None):
    fixture = ["--fixture", "tree", "--scratch", str(directory)]
    if sentinel is not None:
        fixture.extend(("--sentinel", str(sentinel)))
    return life.IsolatedWorker(_api=api, _fixture=tuple(fixture))


def topology(worker, directory):
    child = read_record(directory / "child.json")
    grandchild = read_record(directory / "grandchild.json")
    inventory = worker.inspect_job()
    by_pid = {p["pid"]: p for p in inventory["processes"]}
    expected = {inventory["launcher_pid"], inventory["worker_pid"], child["pid"], grandchild["pid"]}
    require(expected <= set(by_pid) and all(item["alive"] and item["is_member"] for item in by_pid.values()),
            f"missing or uncontained role in the live inventory: expected {sorted(expected)}, observed {inventory}")
    console_image = os.path.normcase(os.path.join(os.environ["SystemRoot"], "System32", "conhost.exe"))
    helpers = [by_pid[pid] for pid in set(by_pid) - expected]
    require(all(os.path.normcase(p["image"]) == console_image and p["parent_pid"] in expected
                for p in helpers), f"unexpected process in live job inventory: {helpers}")
    require(by_pid[grandchild["pid"]]["parent_pid"] == child["pid"] and
            by_pid[child["pid"]]["parent_pid"] == inventory["worker_pid"], "unexpected descendant lineage")
    require(not child["inherited_pipe_candidates"] and not grandchild["inherited_pipe_candidates"],
            "descendant can address a private pipe endpoint")
    return {**inventory, "child": child, "grandchild": grandchild, "console_hosts": helpers}


def a4():
    class LaunchGate(containment_tests.TraceNative):
        def __init__(self):
            super().__init__()
            self.handles = ()
            self.entered, self.release = threading.Event(), threading.Event()

        def raw(self, name, *args):
            if name == "CreateProcessW":
                startup = C.cast(args[-2], C.POINTER(native.StartupInfoEx)).contents.startup
                self.handles = (startup.stdin, startup.stdout, startup.stderr)
                self.entered.set()
                require(self.release.wait(8), "sibling probe did not release native launch")
            return super().raw(name, *args)

    api = LaunchGate()
    sec = native.SecurityAttributes(C.sizeof(native.SecurityAttributes), None, True)
    sentinel = native.Handle(api, api.checked("CreateEventW", C.byref(sec), True, False, None))
    with tempfile.TemporaryDirectory(prefix="mk37-1a-tree-") as scratch, sentinel:
        directory = Path(scratch)
        worker = tree(directory, api=api, sentinel=sentinel.value)
        outcomes = []
        startup = threading.Thread(target=lifecycle_tests.capture, args=(worker.start, outcomes))
        startup.start()
        try:
            require(api.entered.wait(3), "no native launch readiness")
            record = directory / "sibling.json"
            cmd = [sys._base_executable, "-I", "-B", str(SCRIPT), "--sibling", str(record),
                   *map(str, api.handles)]
            with (directory / "sibling-stderr.txt").open("w+b") as errors:
                completed = subprocess.run(cmd, cwd=ROOT, close_fds=True, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=errors, timeout=5)
                errors.seek(0)
                if completed.returncode:
                    print(errors.read(8192).decode("utf-8", "replace"), file=sys.stderr, flush=True)
                require(completed.returncode == 0, f"sibling probe exit code {completed.returncode}")
            sibling = read_record(record)
            require(not sibling["pipe_candidates"], "sibling can address a private pipe endpoint")
            api.release.set()
            startup.join(15)
            require(outcomes == [None], f"worker start failed: {outcomes}")
            proof = topology(worker, directory)
            require(not api.wait(sentinel.value, time.monotonic()), "unrelated event was inherited")
            with worker._cv:
                worker._cv.wait_for(lambda: b"sentinel-call=" in worker._diagnostics, 1)
            require("sentinel-call=0" in worker.snapshot()["diagnostics"], "sentinel rejection not observed")
        finally:
            api.release.set()
            try:
                stopped = cleanup(worker, True)
            finally:
                startup.join(15)
    return {"topology": proof, "concurrent_sibling": sibling, "sentinel_signaled": False,
            "launch": worker_info(worker), "apis": api.trace, "cleanup": stopped}


def failed_worker(fixture, *, payload=None, expected=Exception, api=None):
    worker = life.IsolatedWorker(_fixture=("--fixture", fixture), _api=api)
    start = time.monotonic()
    try:
        try:
            worker.start()
            if payload is None:
                raise AssertionError("unexpected READY")
            start = time.monotonic()
            worker.request(payload)
        except expected as exc:
            elapsed = time.monotonic() - start
            if isinstance(exc, AssertionError):
                raise
            outcome = type(exc).__name__, str(exc)
        else:
            raise AssertionError(f"{fixture} unexpectedly returned a result")
    finally:
        stopped = cleanup(worker)
    require(stopped["state"] == "FAILED", "operation failure did not revoke worker")
    return {"fixture": fixture, "elapsed_s": elapsed, "outcome": outcome, "cleanup": stopped}


def a5():
    report = test_report(unittest.defaultTestLoader.loadTestsFromTestCase(protocol_tests.ProtocolTests))
    worker = life.IsolatedWorker()
    original = wire.encode

    def unknown_operation(frame):
        if frame.kind is not wire.Kind.REQUEST:
            return original(frame)
        body = wire.HEADER.pack(frame.version, frame.kind, frame.request_id, frame.instance)
        body += b'{"op":"unsupported","text":"synthetic"}'
        return wire.LENGTH.pack(len(body)) + body

    try:
        worker.start()
        with patch.object(wire, "encode", unknown_operation):
            try:
                worker.request("synthetic")
            except life.OperationError as exc:
                require(str(exc) == "UNSUPPORTED_OPERATION", "structured error code mismatch")
            else:
                raise AssertionError("missing structured error")
        require(worker.request("still ready") == "still ready", "recoverable error closed worker")
    finally:
        stopped = cleanup(worker)
    def wrong_hello_version(frame):
        if frame.kind is wire.Kind.HELLO:
            frame = wire.Frame(frame.kind, frame.request_id, frame.instance, frame.payload, wire.VERSION + 1)
        return original(frame)

    wrong_hello = life.IsolatedWorker()
    try:
        with patch.object(wire, "encode", wrong_hello_version):
            try:
                wrong_hello.start()
            except wire.ProtocolError as exc:
                require(str(exc) == "UNSUPPORTED_VERSION", "worker version rejection mismatch")
            else:
                raise AssertionError("worker accepted an unsupported HELLO")
    finally:
        rejected_hello = cleanup(wrong_hello)
    return {"codec_tests": report, "recoverable_error": "UNSUPPORTED_OPERATION", "cleanup": stopped,
            "worker_rejected_unsupported_hello": rejected_hello,
            "version_mismatch": failed_worker("version-mismatch", expected=wire.ProtocolError),
            "wrong_request_id": failed_worker("bad-id", payload="wrong ID", expected=wire.ProtocolError)}


def a6():
    class WriteTrace(native.Native):
        request_writes = None

        def raw(self, name, *args):
            if name != "WriteFile" or args[2] < 4096:
                return super().raw(name, *args)
            begin = time.monotonic()
            ok, error = super().raw(name, *args)
            self.request_writes = {"size_bytes": args[2], "elapsed_s": time.monotonic() - begin,
                                   "success": bool(ok), "win32": error}
            return ok, error

    pipe = WriteTrace()
    startup = failed_worker("startup-hang", expected=TimeoutError)
    blocked_write = failed_worker("no-read", payload="x" * wire.MAX_TEXT, expected=TimeoutError, api=pipe)
    require(pipe.request_writes and pipe.request_writes["elapsed_s"] >= life.REQUEST_S - 0.25 and
            not pipe.request_writes["success"], "the actual native write was not observed blocking")
    blocked_write["native_write"] = pipe.request_writes
    stalled_read = failed_worker("partial", payload="partial", expected=TimeoutError)
    for result, marker, budget in (
        (startup, "startup-stalled", life.STARTUP_S),
        (blocked_write, "reader-paused", life.REQUEST_S),
        (stalled_read, "partial-response", life.REQUEST_S),
    ):
        require(marker in result["cleanup"]["diagnostics"] and
                budget - 0.25 <= result["elapsed_s"] <= budget + 1,
                f"{marker} deadline or fixture readiness not observed")
    flooded = life.IsolatedWorker(_fixture=("--fixture", "flood"))
    try:
        flooded.start()
        require(flooded.request("drain diagnostics") == "drain diagnostics", "diagnostic flood blocked")
    finally:
        flood_cleanup = cleanup(flooded)
    require(flood_cleanup["diagnostic_bytes"] == 262_144 and
            len(flood_cleanup["diagnostics"]) == life.DIAGNOSTIC_LIMIT, "diagnostic retention not bounded")
    ack = life.IsolatedWorker(_fixture=("--fixture", "ack-hang"))
    try:
        ack.start()
        started = time.monotonic()
        ack_cleanup = cleanup(ack)
        elapsed = time.monotonic() - started
        require(ack._ack and ack_cleanup["stop_mode"] == "forced" and
                life.GRACE_S - 0.1 <= elapsed <= life.GRACE_S + life.CLEANUP_S,
                "hung ACK did not reach bounded forced shutdown")
    finally:
        ack.stop()

    class DelayedClose(native.Native):
        def raw(self, name, *args):
            if name == "CloseHandle" and worker._job is not None and args[0] == worker._job.job.value:
                with worker._cv:
                    require(worker._cv.wait_for(lambda: b"late-sent" in worker._diagnostics, 3),
                            "fixture did not send a real late reply")
            return super().raw(name, *args)

    worker = life.IsolatedWorker(_api=DelayedClose(), _fixture=("--fixture", "late"))
    try:
        worker.start()
        with patch.object(life, "REQUEST_S", 0.3):
            try:
                worker.request("late synthetic response")
            except TimeoutError:
                pass
            else:
                raise AssertionError("late call did not time out")
    finally:
        late = cleanup(worker)
    require(late["state"] == "FAILED" and "late-sent" in late["diagnostics"], "late reply changed state")
    return {"startup": startup, "blocked_write": blocked_write, "partial_read": stalled_read,
            "flood": {**flood_cleanup, "diagnostics": "<repeated synthetic bytes>"},
            "ack_hung": {"elapsed_s": elapsed, "cleanup": ack_cleanup}, "late": late}


def a8():
    stages = (("CreateJobObjectW", False), ("SetInformationJobObject", False),
              ("CreateProcessW", False), ("IsProcessInJob", False), ("ResumeThread", False),
              ("AssignProcessToJobObject", True))

    class BrokenPipeNative(native.Native):
        writes = 0

        def raw(self, name, *args):
            if name == "WriteFile":
                self.writes += 1
                if self.writes == 2:
                    return 0, 109
            return super().raw(name, *args)

    worker = life.IsolatedWorker(_api=BrokenPipeNative())
    try:
        worker.start()
        try:
            worker.request("broken pipe")
        except native.NativeError as exc:
            require(exc.api == "WriteFile" and exc.code == 109, "wrong broken pipe evidence")
        else:
            raise AssertionError("broken pipe returned a result")
    finally:
        stopped = cleanup(worker)
    crash = failed_worker("crash", payload="crash", expected=EOFError)
    require(any(p["exit_code"] == 71 for p in crash["cleanup"]["exits"].values()), "crash exit code missing")
    return {"native_failures": fault_cases(stages), "injected_broken_pipe": stopped,
            "unexpected_eof": failed_worker("eof", payload="eof", expected=EOFError), "crash": crash}


def breakaway_child():
    # Execute inside the target worker job as a controlled synthetic fixture.
    api = native.Native()
    startup = native.StartupInfo()
    startup.size = C.sizeof(startup)
    info = native.ProcessInfo()
    executable = sys._base_executable
    command = C.create_unicode_buffer(subprocess.list2cmdline(
        [executable, "-I", "-B", str(SCRIPT), "--dormant"],
    ))
    ok, error = api.raw("CreateProcessW", executable, command, None, None, False,
                        native.CREATE_SUSPENDED | native.CREATE_BREAKAWAY_FROM_JOB | native.CREATE_NO_WINDOW,
                        None, str(ROOT), C.byref(startup), C.byref(info))
    result = {"created": bool(ok), "win32": error, "pid": int(info.pid), "resumed": False}
    if ok:
        # Parent observes exact membership while the process stays suspended.
        return result, native.Process(info.pid, native.Handle(api, info.process)), native.Handle(api, info.thread)
    return result, None, None


def a9():
    # Use a worker that starts the saved probe from inside the authoritative job.
    with tempfile.TemporaryDirectory(prefix="mk37-1a-breakaway-") as folder:
        directory = Path(folder)
        worker = life.IsolatedWorker(_fixture=("--probe-breakaway", str(SCRIPT), "--scratch", str(directory)))
        escaped = record = None
        try:
            worker.start()
            record = read_record(directory / "breakaway.json")
            if record["created"]:
                escaped = native.Process.open(worker._job.api, record["pid"])
            probe = worker.inspect_job()
            require(any(p["pid"] == record["probe_pid"] and p["is_member"] and p["alive"]
                        for p in probe["processes"]), "breakaway probe was not in the authoritative job")
            if record["created"]:
                require(worker._job.api.is_member(escaped.handle.value, worker._job.job.value),
                        "suspended breakaway child is outside authoritative job")
                (directory / "observed").touch(exist_ok=False)
                require(escaped.ended(time.monotonic() + 3), "breakaway fixture did not terminate suspended child")
            else:
                require(record["win32"] == 5, "breakaway was denied for an unexpected reason")
        finally:
            # Let the probe clean its own suspended process even on a failed verdict.
            (directory / "observed").touch(exist_ok=True)
            try:
                if record is not None:
                    probe_cleanup = read_record(directory / "breakaway-cleanup.json", timeout=5)
                    require(probe_cleanup["verified"], "breakaway helper cleanup not verified")
                if escaped is not None:
                    require(escaped.ended(time.monotonic() + 3), "breakaway process cleanup not verified")
            finally:
                if escaped is not None:
                    escaped.handle.close()
                stopped = cleanup(worker, True)
    return {"attempt": record, "probe_topology": probe, "probe_cleanup": probe_cleanup, "cleanup": stopped}


def open_tree(info):
    api, handles = native.Native(), []
    try:
        for row in info["processes"]:
            process = native.Process.open(api, row["pid"])
            handles.append(process)
            require(row["is_member"] and row["alive"] and
                    process.identity()["created_filetime"] == row["created_filetime"] and not process.ended(),
                    "tree process identity or liveness changed")
        return handles
    except BaseException:
        close_tree(handles)
        raise


def close_tree(handles):
    for process in handles:
        process.handle.close()


def alive(handles):
    require(bool(handles) and all(not process.ended() for process in handles), "expected tree is not alive")


def observe_exit(handles, start):
    deadline = start + OBSERVATION_S
    exits = {}
    for process in handles:
        require(process.ended(deadline), f"target PID {process.pid} did not exit")
        exits[process.pid] = {"elapsed_s": time.monotonic() - start, "exit_code": process.exit_code()}
    return exits


def causal_close(target_dir, control_dir):
    target, control = tree(target_dir), tree(control_dir)
    targets, controls = [], []
    try:
        target.start()
        control.start()
        target_info, control_info = topology(target, target_dir), topology(control, control_dir)
        targets, controls = open_tree(target_info), open_tree(control_info)
        alive(targets)
        alive(controls)
        started = time.monotonic()
        target_cleanup = cleanup(target, True)
        require(target_cleanup["stop_mode"] == "forced", "target used protocol shutdown")
        closed = target_cleanup["close_monotonic"]
        require(closed >= started, "last-handle closure timing missing")
        exits = observe_exit(targets, closed)
        require(all(row["elapsed_s"] <= OBSERVATION_S for row in exits.values()), "target exit deadline missed")
        alive(controls)
    finally:
        try:
            cleanup(target, True)
        finally:
            try:
                control_cleanup = cleanup(control, True)
            finally:
                close_tree(targets)
                close_tree(controls)
    return {"target": target_info, "control": control_info, "target_exits": exits,
            "control_alive_before_and_after": True, "target_cleanup": target_cleanup,
            "control_cleanup": control_cleanup}


def supervisor_process(directory):
    command = [sys._base_executable, "-I", "-B", str(SCRIPT), "--supervisor", str(directory),
               sys.executable, sys._base_executable]
    return subprocess.Popen(command, cwd=ROOT, close_fds=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def exit_owned(supervisor):
    if supervisor is not None and supervisor.poll() is None:
        supervisor.kill()
    if supervisor is not None:
        return supervisor.wait(timeout=OBSERVATION_S)
    return None


def causal_supervisor(target_dir, control_dir):
    target, control = None, None
    targets, controls = [], []
    try:
        target = supervisor_process(target_dir)
        control = supervisor_process(control_dir)
        target_ready = read_record(target_dir / "supervisor.json", timeout=20)
        control_ready = read_record(control_dir / "supervisor.json", timeout=20)
        require(target_ready["owner"]["pid"] == target.pid and control_ready["owner"]["pid"] == control.pid,
                "supervisor identity mismatch")
        context_keys = ("in_ambient_job", "elevated", "integrity_rid", "image")
        require(all(target_ready["owner"].get(key) == control_ready["owner"].get(key) for key in context_keys),
                "disposable supervisors have different observed security contexts")
        targets, controls = open_tree(target_ready["tree"]), open_tree(control_ready["tree"])
        alive(targets)
        alive(controls)
        require(target.poll() is None and control.poll() is None, "disposable owner already exited")
        started = time.monotonic()
        exit_code = exit_owned(target)
        elapsed = time.monotonic() - started
        exits = observe_exit(targets, started)
        alive(controls)
        require(control.poll() is None and elapsed <= OBSERVATION_S, "control supervisor or deadline failed")
    finally:
        try:
            exit_owned(target)
        finally:
            try:
                exit_owned(control)
                control_exits = observe_exit(controls, time.monotonic()) if controls else {}
            finally:
                close_tree(targets)
                close_tree(controls)
    return {"target": target_ready, "control": control_ready, "supervisor_exit_code": exit_code,
            "supervisor_elapsed_s": elapsed, "target_exits": exits, "control_exits": control_exits,
            "control_alive_before_and_after": True, "observer_kept_only_process_handles": True}


def a10():
    with tempfile.TemporaryDirectory(prefix="mk37-1a-causal-") as folder:
        paths = tuple(Path(folder) / suffix for suffix in ("close-target", "close-control", "dead-target", "dead-control"))
        for path in paths:
            path.mkdir()
        return {"final_handle": causal_close(*paths[:2]), "supervisor_termination": causal_supervisor(*paths[2:])}


def leak_counts():
    import psutil
    process = psutil.Process()
    return {"native_handles": process.num_handles(), "native_threads": process.num_threads(),
            "owned_python_threads": sum(t.name.startswith("mk37-worker-") for t in threading.enumerate())}


def a11_dedicated():
    for _ in range(3):
        exercise("primary")
    # Ensure the first sample includes any library initialization.
    baseline = leak_counts()
    counts = []
    for index in range(50):
        if index < 25:
            exercise("primary")
        else:
            site, fallback = (("CreateProcessW", False), ("IsProcessInJob", False),
                              ("ResumeThread", False), ("SetInformationJobObject", False),
                              ("AssignProcessToJobObject", True))[(index - 25) % 5]
            fault_cases(((site, fallback),))
        current = leak_counts()
        counts.append(current)
        require(current == baseline, f"quiescent counts changed in cycle {index + 1}: {current} vs {baseline}")
    return {"warmup": 3, "successful": 25, "injected_failure": 25, "baseline": baseline, "counts": counts}


def a11():
    with tempfile.TemporaryDirectory(prefix="mk37-1a-leaks-") as folder:
        report = Path(folder) / "leaks.json"
        command = [sys.executable, "-I", "-B", str(SCRIPT), "--leaks", str(report)]
        completed = subprocess.run(command, cwd=ROOT, close_fds=True, capture_output=True, timeout=75, text=True)
        print(completed.stdout + completed.stderr, end="", flush=True)
        require(completed.returncode == 0, "dedicated leak harness failed")
        return {"command": command, "exit_code": completed.returncode, **read_record(report)}


def a12(before, after, source_before, source_after):
    new_refs = set(after["refs"]) - set(before["refs"])
    gone_refs = set(before["refs"]) - set(after["refs"])
    added = set(after["status"]) - set(before["status"])
    removed = set(before["status"]) - set(after["status"])
    unexpected = sorted(line for line in added if not (
        line.startswith("?? jarvis_evidence/B2B_1A/") or line[3:] in SOURCES
    ))
    require(not (new_refs or gone_refs or removed or unexpected) and
            before["index"] == after["index"] and before["head"] == after["head"] == HEAD
            and before["branch"] == after["branch"] == BRANCH and source_before == source_after,
            "Git or exercised source checks changed; review the per-run evidence")
    return {"git_ref_added": [], "git_ref_removed": [], "status_added": sorted(added), "status_removed": [],
            "sources_match": True, "owner_preflight": "PENDING", "owner_registry_comparison": "PENDING"}


EXPECTED = {
    "A1": "record Windows, Python, token and ambient job evidence",
    "A2": "primary suspended JOB_LIST launch completes echo and graceful cleanup",
    "A3": "forced test-only fallback succeeds; injected failures never execute worker",
    "A4": "complete live tree is contained and no unrelated process inherits a private endpoint",
    "A5": "bounded framing, version handling and correlation reject invalid input",
    "A6": "blocked I/O, stalled handshake and ACK, and a real late response respect deadlines",
    "A7": "synchronized startup/request/shutdown races and repeated cleanup are safe",
    "A8": "native and channel failures surface and release owned resources",
    "A9": "explicit breakaway denies creation or produces an exactly contained suspended process",
    "A10": "both causal tests observe target exits and survival of a separate live control",
    "A11": "25 successful and 25 failed cycles return to post-warm-up counts",
    "A12": "Git and source checks pass; owner independently verifies protected content and registry",
}


def _case(label, call):
    started = time.monotonic()
    print(f"{label}: {EXPECTED[label]}", flush=True)
    try:
        evidence = call()
        status = "BLOCKED" if label == "A12" else "PASS"
    except Blocked as exc:
        status, evidence = "BLOCKED", {"error": str(exc)}
    except Exception as exc:
        status, evidence = "FAIL", {"error": str(exc), "traceback": traceback.format_exc()}
        print(evidence["traceback"], flush=True)
    result = {"expected": EXPECTED[label], "classification": status,
              "elapsed_s": time.monotonic() - started, "observed": evidence}
    print(f"{label}: {status} ({result['elapsed_s']:.3f}s)", flush=True)
    return result


def run(args):
    if os.name != "nt":
        raise Blocked("native Windows environment required")
    source_before = hashes()
    if args.mode == "owner":
        if args.expected_sources is None:
            raise Blocked("owner run requires the Codex source manifest")
        approved = json.loads(Path(args.expected_sources).read_text(encoding="utf-8"))
        require(approved["before"] == approved["after"] == source_before, "owner source hash mismatch")
    elif args.expected_sources:
        raise Blocked("source comparison input is only used by owner mode")
    before = git_state()
    if before["head"] != HEAD or before["branch"] != BRANCH:
        raise Blocked("unexpected repository HEAD or branch")
    if not EVIDENCE.parent.is_dir() or EVIDENCE.parent.stat(follow_symlinks=False).st_file_attributes & 0x400:
        raise Blocked("approved evidence root absent or redirected")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    output = EVIDENCE / args.mode / run_id
    for parent in (EVIDENCE, output.parent):
        if parent.exists() and (not parent.is_dir() or parent.stat(follow_symlinks=False).st_file_attributes & 0x400):
            raise Blocked("evidence subtree is redirected")
    output.mkdir(parents=True, exist_ok=False)
    recorded = {"executable": sys.executable, "argv": [
                    sys.executable, "-I", "-B", str(SCRIPT), *sys.argv[1:]],
                "cwd": os.getcwd(), "python": sys.version, "base_executable": sys._base_executable,
                "windows": platform.platform(), "mode": args.mode, "git_before": before, "cases": {}}
    for name in SOURCES:
        original = (ROOT / name).read_bytes()
        require(hashlib.sha256(original).hexdigest() == source_before[name], f"source changed before capture: {name}")
        copy = output / "sources" / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(original)
    save_json(output / "source-manifest.json", {"before": source_before, "after": None})
    result_path = output / "results.json"
    with (output / "stdout.txt").open("w", encoding="utf-8") as stdout, \
            (output / "stderr.txt").open("w", encoding="utf-8") as stderr:
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = Tee(old_out, stdout), Tee(old_err, stderr)
        try:
            print(f"Evidence: {output}", flush=True)
            print(f"Harness SHA-256: {source_before[SCRIPT.relative_to(ROOT).as_posix()]}", flush=True)
            return execute(args, recorded, before, source_before, output, result_path)
        finally:
            sys.stdout, sys.stderr = old_out, old_err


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


def execute(args, record, before, source_before, output, result_path):
    print(json.dumps({key: record[key] for key in ("argv", "cwd", "python", "windows", "mode")}), flush=True)
    if args.mode == "focused":
        try:
            record["focused"] = test_report(unittest.defaultTestLoader.loadTestsFromModule(module) for module in MODULES)
            code = 0
        except Exception:
            record["focused_error"] = traceback.format_exc()
            print(record["focused_error"], file=sys.stderr, flush=True)
            code = 1
    else:
        cases = (
            ("A1", a1),
            ("A2", lambda: exercise("primary")),
            ("A3", lambda: {"launch": exercise("fallback"), "injection": fault_cases((
                ("AssignProcessToJobObject", True), ("IsProcessInJob", True),
                ("ResumeThread", True), ("CreateProcessW", False)))}),
            ("A4", a4), ("A5", a5), ("A6", a6),
            ("A7", lambda: test_report(unittest.defaultTestLoader.loadTestsFromTestCase(lifecycle_tests.LifecycleTests))),
            ("A8", a8), ("A9", a9), ("A10", a10), ("A11", a11),
        )
        for label, call in cases:
            record["cases"][label] = _case(label, call)
            save_json(result_path, record)
        code = 0
    after, source_after = git_state(), hashes()
    record["git_after"] = after
    save_json(output / "source-manifest.json", {"before": source_before, "after": source_after})
    record["cases"]["A12"] = _case("A12", lambda: a12(before, after, source_before, source_after))
    if any(case["classification"] == "FAIL" for case in record["cases"].values()):
        code = 1
    elif any(label != "A12" and case["classification"] == "BLOCKED"
             for label, case in record["cases"].items()):
        code = 2
    record["exit_code"] = code
    save_json(result_path, record)
    print(f"Saved results: {result_path}", flush=True)
    return code


def supervise(folder, executable, base):
    directory = Path(folder)
    worker = life.IsolatedWorker(executable, base, _fixture=("--fixture", "tree", "--scratch", folder))
    try:
        worker.start()
        scratch_json(directory / "supervisor.json", {"owner": _environment(), "tree": topology(worker, directory)})
        time.sleep(55)
    except Exception:
        scratch_json(directory / "error.json", {"error": traceback.format_exc()})
        return 1
    finally:
        worker.stop(_test_force=True)
    return 0


def record_breakaway(folder):
    directory = Path(folder)
    result, process, thread = breakaway_child()
    try:
        result["probe_pid"] = os.getpid()
        scratch_json(directory / "breakaway.json", result)
        deadline = time.monotonic() + 6
        while not (directory / "observed").exists() and time.monotonic() < deadline:
            time.sleep(0.025)
    finally:
        cleaned = {"verified": not process, "pid": result["pid"]}
        if process:
            try:
                process.handle.api.checked("TerminateProcess", process.handle.value, 93)
                require(process.ended(time.monotonic() + 3), "breakaway child exit not verified")
                cleaned.update(verified=True, exit_code=process.exit_code())
            finally:
                thread.close()
                process.handle.close()
        scratch_json(directory / "breakaway-cleanup.json", cleaned)


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--dormant"]:
        time.sleep(30)
        return 0
    if argv[:1] == ["--sibling"]:
        api = native.Native()
        probes = [{"handle": value, **api.probe_handle("GetFileType", value)}
                  for value in map(int, argv[2:])]
        found = [item["handle"] for item in probes if item["result"] == 3]
        save_json(Path(argv[1]), {"pid": os.getpid(), "pipe_candidates": found, "probes": probes})
        return 0
    if argv[:1] == ["--supervisor"]:
        return supervise(*argv[1:])
    if argv[:1] == ["--breakaway"]:
        record_breakaway(argv[1])
        return 0
    if argv[:1] == ["--leaks"]:
        save_json(Path(argv[1]), a11_dedicated())
        return 0
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=("focused", "codex", "owner"))
    parser.add_argument("--expected-sources")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Blocked as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
