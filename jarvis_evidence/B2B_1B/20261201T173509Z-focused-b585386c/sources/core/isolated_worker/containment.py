"""Windows Job Object ownership and suspended process creation."""

from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import subprocess
import threading
import time
from dataclasses import dataclass

CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
STARTF_USESTDHANDLES = 0x00000100
HANDLE_LIST = 0x00020002
JOB_LIST = 0x0002000D
KILL_ON_CLOSE = 0x2000
JOB_MEMORY_LIMIT = 0x0200
BREAKAWAY_FLAGS = 0x1800
INHERIT = 1
PROCESS_QUERY_AND_WAIT = 0x00101000
INVALID_HANDLE = C.c_void_p(-1).value
WAIT_TIMEOUT = 258
_LAUNCH_LOCK = threading.Lock()


class BasicLimits(C.Structure):
    _fields_ = [
        ("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", W.DWORD),
        ("min_ws", C.c_size_t), ("max_ws", C.c_size_t), ("active", W.DWORD),
        ("affinity", C.c_size_t), ("priority", W.DWORD), ("scheduling", W.DWORD),
    ]


class ExtendedLimits(C.Structure):
    _fields_ = [("basic", BasicLimits), ("io", C.c_uint64 * 6),
                ("process_mem", C.c_size_t), ("job_mem", C.c_size_t),
                ("peak_process_mem", C.c_size_t), ("peak_job_mem", C.c_size_t)]


class SecurityAttributes(C.Structure):
    _fields_ = [("size", W.DWORD), ("descriptor", W.LPVOID), ("inherit", W.BOOL)]


class StartupInfo(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR),
        ("title", W.LPWSTR),
        *((name, W.DWORD) for name in ("x", "y", "xsize", "ysize", "xchars",
                                       "ychars", "fill", "flags")),
        ("show", W.WORD), ("reserved_size", W.WORD), ("reserved_bytes", W.LPVOID),
        ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE),
    ]


class StartupInfoEx(C.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", W.LPVOID)]


class ProcessInfo(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE),
                ("pid", W.DWORD), ("tid", W.DWORD)]


class ProcessEntry(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
        ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
        ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
        ("exe", W.WCHAR * 260),
    ]


class NativeError(OSError):
    def __init__(self, api, code):
        self.api, self.code = api, code
        super().__init__(f"{api} failed (Win32 {code})")


class ContainmentError(RuntimeError):
    pass


class CleanupError(ContainmentError):
    pass


class Native:
    def __init__(self):
        if os.name != "nt":
            raise ContainmentError("Checkpoint 1A requires Windows")
        self.dll = C.WinDLL("kernel32", use_last_error=True)
        self.compare_handles = C.WinDLL("KernelBase", use_last_error=True).CompareObjectHandles
        self.compare_handles.argtypes = [W.HANDLE, W.HANDLE]
        self.compare_handles.restype = W.BOOL
        h, d, p, b = W.HANDLE, W.DWORD, W.LPVOID, W.BOOL
        pd, ph = C.POINTER(d), C.POINTER(h)
        signatures = {
            "CreateJobObjectW": (h, p, W.LPCWSTR),
            "SetInformationJobObject": (b, h, C.c_int, p, d),
            "QueryInformationJobObject": (b, h, C.c_int, p, d, pd),
            "GetHandleInformation": (b, h, pd),
            "SetHandleInformation": (b, h, d, d),
            "CloseHandle": (b, h),
            "CreatePipe": (b, ph, ph, C.POINTER(SecurityAttributes), d),
            "InitializeProcThreadAttributeList": (b, p, d, d, C.POINTER(C.c_size_t)),
            "UpdateProcThreadAttribute": (b, p, d, C.c_size_t, p, C.c_size_t, p, p),
            "DeleteProcThreadAttributeList": (None, p),
            "CreateProcessW": (b, W.LPCWSTR, W.LPWSTR, p, p, b, d, p, W.LPCWSTR, p,
                               C.POINTER(ProcessInfo)),
            "AssignProcessToJobObject": (b, h, h),
            "IsProcessInJob": (b, h, h, C.POINTER(b)),
            "ResumeThread": (d, h),
            "WaitForSingleObject": (d, h, d),
            "TerminateProcess": (b, h, W.UINT),
            "TerminateJobObject": (b, h, W.UINT),
            "GetExitCodeProcess": (b, h, pd),
            "OpenProcess": (h, d, b, d),
            "OpenThread": (h, d, b, d),
            "CancelSynchronousIo": (b, h),
            "ReadFile": (b, h, p, d, pd, p),
            "WriteFile": (b, h, p, d, pd, p),
            "QueryFullProcessImageNameW": (b, h, d, W.LPWSTR, pd),
            "GetProcessTimes": (b, h, *([C.POINTER(W.FILETIME)] * 4)),
            "CreateToolhelp32Snapshot": (h, d, d),
            "Process32FirstW": (b, h, C.POINTER(ProcessEntry)),
            "Process32NextW": (b, h, C.POINTER(ProcessEntry)),
            "SetEvent": (b, h),
            "CreateEventW": (h, p, b, b, W.LPCWSTR),
            "GetFileType": (d, h),
        }
        for name, signature in signatures.items():
            fn = getattr(self.dll, name)
            fn.restype, fn.argtypes = signature[0], signature[1:]

    def raw(self, name, *args):
        C.set_last_error(0)
        fn = self.compare_handles if name == "CompareObjectHandles" else getattr(self.dll, name)
        value = fn(*args)
        return value, C.get_last_error()

    def checked(self, name, *args):
        value, error = self.raw(name, *args)
        if not value:
            raise NativeError(name, error)
        return value

    def probe_handle(self, name, *args):
        """An absent candidate in a probe can be reported as invalid-handle SEH."""
        try:
            value, error = self.raw(name, *args)
        except OSError as exc:
            code = getattr(exc, "winerror", None)
            if code is None or code & 0xffffffff != 0xc0000008:
                raise
            return {"result": 0, "win32": None, "ntstatus": "0xc0000008"}
        # CompareObjectHandles documents a false result for different objects.
        if not value and name != "CompareObjectHandles" and error not in (0, 6, 87):
            raise NativeError(name, error)
        return {"result": int(value), "win32": error}

    def wait(self, handle, deadline):
        ms = max(0, min(0xfffffffe, int((deadline - time.monotonic()) * 1000 + 0.999)))
        result, error = self.raw("WaitForSingleObject", handle, ms)
        if result not in (0, WAIT_TIMEOUT):
            raise NativeError("WaitForSingleObject", error)
        return result == 0

    def is_member(self, process, job):
        answer = W.BOOL()
        self.checked("IsProcessInJob", process, job, C.byref(answer))
        return bool(answer.value)

    def members(self, job, deadline=None):
        for capacity in (4, 16, 64, 256, 1024, 4096, 16384):
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("job inventory deadline")
            ids = (C.c_size_t * capacity)()
            buffer = C.create_string_buffer(8 + C.sizeof(ids))
            size = W.DWORD()
            ok, error = self.raw("QueryInformationJobObject", job, 3, buffer,
                                 len(buffer), C.byref(size))
            assigned = W.DWORD.from_buffer(buffer).value
            returned = W.DWORD.from_buffer(buffer, 4).value
            if ok and returned == assigned and returned <= capacity:
                return tuple(C.c_size_t.from_buffer(buffer, 8 + i * C.sizeof(C.c_size_t)).value
                             for i in range(returned))
            if not ok and error != 234:
                raise NativeError("QueryInformationJobObject(process list)", error)
        raise ContainmentError("job inventory exceeds bounded capacity")

    def parent_pid(self, pid):
        snap, error = self.raw("CreateToolhelp32Snapshot", 2, 0)
        if not snap or snap == INVALID_HANDLE:
            raise NativeError("CreateToolhelp32Snapshot", error)
        with Handle(self, snap) as handle:
            entry = ProcessEntry()
            entry.size = C.sizeof(entry)
            ok, error = self.raw("Process32FirstW", handle.value, C.byref(entry))
            while ok:
                if entry.pid == pid:
                    return int(entry.parent)
                ok, error = self.raw("Process32NextW", handle.value, C.byref(entry))
            if error != 18:
                raise NativeError("Toolhelp process inventory", error)
        raise ContainmentError("interpreter absent from process inventory")

    def read(self, handle, maximum):
        buffer, count = C.create_string_buffer(maximum), W.DWORD()
        ok, error = self.raw("ReadFile", handle, buffer, maximum, C.byref(count), None)
        if not ok and error not in (109, 232, 233):
            raise NativeError("ReadFile", error)
        return buffer.raw[:count.value]

    def write(self, handle, data):
        count = W.DWORD()
        self.checked("WriteFile", handle, data, len(data), C.byref(count), None)
        if not count.value:
            raise ContainmentError("pipe write made no progress")
        return count.value


class Handle:
    """One owning handle. A failed close remains reportable and retryable."""

    def __init__(self, api, value):
        self.api, self.value = api, value
        self._lock = threading.Lock()

    def close(self):
        with self._lock:
            if self.value:
                self.api.checked("CloseHandle", self.value)
                self.value = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


@dataclass
class Process:
    pid: int
    handle: Handle

    @classmethod
    def open(cls, api, pid):
        return cls(pid, Handle(api, api.checked("OpenProcess", PROCESS_QUERY_AND_WAIT, False, pid)))

    def ended(self, deadline=None):
        return self.handle.api.wait(self.handle.value, time.monotonic() if deadline is None else deadline)

    def identity(self):
        api = self.handle.api
        image, size = C.create_unicode_buffer(32768), W.DWORD(32768)
        api.checked("QueryFullProcessImageNameW", self.handle.value, 0, image, C.byref(size))
        times = [W.FILETIME() for _ in range(4)]
        api.checked("GetProcessTimes", self.handle.value, *(C.byref(t) for t in times))
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return {"pid": self.pid, "image": image.value, "created_filetime": created}

    def exit_code(self):
        code = W.DWORD()
        self.handle.api.checked("GetExitCodeProcess", self.handle.value, C.byref(code))
        return code.value


class LaunchGuard:
    """A late native return cannot pass a cancelled launch's next checkpoint."""

    def __init__(self, deadline):
        self.deadline = deadline
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self._resuming_job = None

    def check(self):
        if self.cancelled.is_set() or time.monotonic() >= self.deadline:
            raise TimeoutError("launch cancelled or expired")

    def cancel(self):
        self.cancelled.set()
        with self._lock:
            job = self._resuming_job
        if job is not None:
            # ResumeThread does not use the job handle. During this stage,
            # closing it invalidates the suspended process even if resume
            # has not returned. No HELLO is issued until launch succeeds.
            job.close()

    def resume(self, api, job, thread):
        with self._lock:
            self.check()
            self._resuming_job = job
        try:
            self.check()
            return api.raw("ResumeThread", thread.value)
        finally:
            with self._lock:
                self._resuming_job = None


class JobProcess:
    def __init__(self, api, job, root, stdin, stdout, stderr, mode, flags, command):
        self.api, self.job, self.root = api, job, root
        self.stdin, self.stdout, self.stderr = stdin, stdout, stderr
        self.mode, self.flags = mode, flags
        self.command = command
        self.processes = {root.pid: root}
        self.worker = None

    def verify_worker(self, pid, expected_image):
        process = self.root if pid == self.root.pid else Process.open(self.api, pid)
        try:
            identity = process.identity()
            root = self.root.identity()
            if (process.ended() or self.root.ended()
                    or not self.api.is_member(process.handle.value, self.job.value)
                    or identity["created_filetime"] < root["created_filetime"]
                    or (pid != self.root.pid and self.api.parent_pid(pid) != self.root.pid)
                    or os.path.normcase(os.path.realpath(identity["image"])) !=
                    os.path.normcase(os.path.realpath(expected_image))):
                raise ContainmentError("worker identity, lineage or exact job membership mismatch")
        except BaseException:
            if process is not self.root:
                process.handle.close()
            raise
        self.processes[pid] = self.worker = process
        return identity

    def track_inventory(self, deadline):
        ids = self.api.members(self.job.value, deadline)
        for pid in ids:
            if pid in self.processes:
                continue
            try:
                process = Process.open(self.api, pid)
            except NativeError as exc:
                if exc.code == 87 and pid not in self.api.members(self.job.value, deadline):
                    continue
                raise
            try:
                if not self.api.is_member(process.handle.value, self.job.value):
                    if pid not in self.api.members(self.job.value, deadline):
                        process.handle.close()
                        continue
                    raise ContainmentError("job inventory changed during handle acquisition")
                self.processes[pid] = process
            except BaseException:
                process.handle.close()
                raise
        return ids


def _read_limits(api, job):
    limits, flags = ExtendedLimits(), W.DWORD()
    api.checked("QueryInformationJobObject", job, 9, C.byref(limits), C.sizeof(limits), None)
    api.checked("GetHandleInformation", job, C.byref(flags))
    return limits, flags.value


def _job_limits(api, job, commit_cap=None):
    limits, flags = _read_limits(api, job)
    value = limits.basic.flags
    if not value & KILL_ON_CLOSE or value & BREAKAWAY_FLAGS or flags & INHERIT:
        raise ContainmentError("unexpected job policy or inheritable job handle")
    if commit_cap is not None and (not value & JOB_MEMORY_LIMIT or limits.job_mem != commit_cap):
        raise ContainmentError("job commit limit readback mismatch")
    return value


def _pipe(api, owned, parent_reads):
    read, write = W.HANDLE(), W.HANDLE()
    # Start with neither end inheritable. Scope inheritable child ends to
    # the coordinated native launch and close them before releasing its lock.
    api.checked("CreatePipe", C.byref(read), C.byref(write), None, 4096)
    reader, writer = Handle(api, read.value), Handle(api, write.value)
    owned.extend((reader, writer))
    return (reader, writer) if parent_reads else (writer, reader)


def _create(api, executable, argv, cwd, job, child, fallback, guard):
    size = C.c_size_t()
    count = 1 if fallback else 2
    ok, error = api.raw("InitializeProcThreadAttributeList", None, count, 0, C.byref(size))
    if ok or error != 122 or not size.value:
        raise NativeError("InitializeProcThreadAttributeList(sizing)", error)
    attributes = C.create_string_buffer(size.value)
    api.checked("InitializeProcThreadAttributeList", attributes, count, 0, C.byref(size))
    try:
        handles = (W.HANDLE * 3)(*(h.value for h in child))
        jobs = (W.HANDLE * 1)(job.value)
        api.checked("UpdateProcThreadAttribute", attributes, 0, HANDLE_LIST, handles,
                    C.sizeof(handles), None, None)
        if not fallback:
            api.checked("UpdateProcThreadAttribute", attributes, 0, JOB_LIST, jobs,
                        C.sizeof(jobs), None, None)
        setup = StartupInfoEx()
        setup.startup.size = C.sizeof(setup)
        setup.startup.flags = STARTF_USESTDHANDLES
        setup.startup.stdin, setup.startup.stdout, setup.startup.stderr = handles
        setup.attributes = C.cast(attributes, W.LPVOID)
        info = ProcessInfo()
        command_line = subprocess.list2cmdline([
            executable, *argv, "--pipe-handles", *(str(value) for value in handles),
        ])
        command = C.create_unicode_buffer(command_line)
        entries = [f"{key}={os.environ[key]}" for key in ("SystemDrive", "SystemRoot", "TEMP", "TMP", "WINDIR")
                   if key in os.environ]
        environment = C.create_unicode_buffer("\0".join(entries) + "\0")
        flags = CREATE_SUSPENDED | CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        guard.check()
        api.checked("CreateProcessW", executable, command, None, None, True, flags,
                    environment, cwd, C.byref(setup), C.byref(info))
        return info, command_line
    finally:
        api.raw("DeleteProcThreadAttributeList", attributes)


def launch(executable, argv, cwd, guard, *, api=None, _test_fallback=False, commit_cap=None):
    """Acquire and verify one suspended launch. No automatic fallback in 1A."""
    api = api or Native()
    executable, cwd = os.fspath(executable), os.fspath(cwd)
    if not Path(executable).is_absolute() or not Path(cwd).is_absolute():
        raise ValueError("executable and working directory must be absolute")
    if commit_cap is not None and (type(commit_cap) is not int or not 0 < commit_cap <= 2**31 or _test_fallback):
        raise ValueError("invalid characterization job cap or launch path")
    owned = []
    root = job = thread = None
    assigned = handed_off = False
    try:
        guard.check()
        job = Handle(api, api.checked("CreateJobObjectW", None, None))
        owned.append(job)
        limits = ExtendedLimits()
        limits.basic.flags = KILL_ON_CLOSE
        if commit_cap is not None:
            limits.basic.flags |= JOB_MEMORY_LIMIT
            limits.job_mem = commit_cap
        api.checked("SetInformationJobObject", job.value, 9, C.byref(limits), C.sizeof(limits))
        guard.check()
        stdin, child_in = _pipe(api, owned, False)
        stdout, child_out = _pipe(api, owned, True)
        stderr, child_err = _pipe(api, owned, True)
        child = (child_in, child_out, child_err)
        with _LAUNCH_LOCK:
            guard.check()
            try:
                for handle in child:
                    api.checked("SetHandleInformation", handle.value, INHERIT, INHERIT)
                info, command = _create(api, executable, argv, cwd, job, child, _test_fallback, guard)
                root = Process(info.pid, Handle(api, info.process))
                thread = Handle(api, info.thread)
                owned.extend((root.handle, thread))
                assigned = not _test_fallback
            finally:
                for handle in child:
                    handle.close()
        guard.check()
        if _test_fallback:
            api.checked("AssignProcessToJobObject", job.value, root.handle.value)
            assigned = True
        guard.check()
        if not api.is_member(root.handle.value, job.value):
            raise ContainmentError("suspended launcher is outside the exact job")
        policy = _job_limits(api, job.value, commit_cap)
        guard.check()
        resumed, error = guard.resume(api, job, thread)
        if resumed == 0xffffffff:
            raise NativeError("ResumeThread", error)
        if resumed != 1:
            raise ContainmentError(f"ResumeThread returned unexpected suspend count {resumed}")
        guard.check()
        thread.close()
        result = JobProcess(api, job, root, stdin, stdout, stderr,
                            "suspended_assignment" if _test_fallback else "job_list", policy, command)
        result.commit_cap = commit_cap
        handed_off = True
        return result
    finally:
        if not handed_off:
            errors = []
            if root:
                deadline = time.monotonic() + 5
                try:
                    if assigned:
                        job.close()
                    elif not root.ended():
                        api.checked("TerminateProcess", root.handle.value, 91)
                    if not root.ended(deadline):
                        raise ContainmentError("could not verify failed launch process exit")
                except Exception as exc:
                    errors.append(exc)
            for handle in reversed(owned):
                try:
                    handle.close()
                except Exception as exc:
                    errors.append(exc)
            if errors:
                raise CleanupError("failed launch cleanup: " + "; ".join(map(str, errors)))
