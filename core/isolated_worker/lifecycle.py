"""One contained worker instance with bounded communication and cleanup."""

from __future__ import annotations

import base64
import hashlib

from collections import deque
from dataclasses import dataclass
from enum import Enum
import os
from pathlib import Path
import sys
import threading
import time
import uuid

from . import containment as native
from . import protocol as wire
from ..resource_manager import WHISPER_CHARACTERIZATION_MODEL, WHISPER_SMALL_CHARACTERIZATION_MODEL

STARTUP_S = 15.0
REQUEST_S = 5.0
LOAD_S = 120.0
DECODE_S = 30.0
GRACE_S = 3.0
CLEANUP_S = 5.0
DIAGNOSTIC_LIMIT = 65_536
_POLL_S = 0.025


class State(str, Enum):
    NEW = "NEW"
    STARTING = "STARTING"
    READY = "READY"
    BUSY = "BUSY"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class Unavailable(RuntimeError):
    pass


class OperationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Failure:
    """A result without traceback references to threads and owning objects."""

    kind: type
    detail: str
    api: str | None = None
    win32: int | None = None

    @classmethod
    def capture(cls, error):
        if isinstance(error, native.NativeError):
            return cls(native.NativeError, str(error), error.api, error.code)
        return cls(type(error), str(error))

    def exception(self):
        if self.kind is native.NativeError:
            return native.NativeError(self.api, self.win32)
        if self.kind in (TimeoutError, EOFError, Unavailable, OperationError,
                         wire.ProtocolError, native.ContainmentError, native.CleanupError):
            return self.kind(self.detail)
        return RuntimeError(f"{self.kind.__name__}: {self.detail}")


@dataclass
class Ticket:
    request_id: int
    expected: wire.Kind
    deadline: float
    done: bool = False
    result: dict | None = None
    error: Failure | None = None
    operation: str | None = None

    def finish(self, result=None, error=None):
        if not self.done:
            self.done = True
            self.result, self.error = result, error


class PipeLane:
    """A pipe with a single I/O owner and a retained cancellation handle."""

    def __init__(self, name, pipe, operation, failed):
        self.pipe = pipe
        self.cancelled = threading.Event()
        self.error = None
        self._handle = None
        self._lock = threading.Lock()
        self.thread = threading.Thread(
            target=self._run, args=(operation, failed), name=f"mk37-worker-{name}", daemon=True,
        )

    def _run(self, operation, failed):
        try:
            api = self.pipe.api
            with self._lock:
                self._handle = native.Handle(api, api.checked(
                    "OpenThread", 1, False, threading.get_native_id(),
                ))
            if not self.cancelled.is_set():
                operation(self)
        except Exception as exc:
            if not self.cancelled.is_set():
                failed(exc)
        finally:
            try:
                self.pipe.close()
            except Exception as exc:
                self.error = exc
            with self._lock:
                if self._handle is not None:
                    try:
                        self._handle.close()
                    except Exception as exc:
                        self.error = exc

    def cancel(self):
        self.cancelled.set()
        with self._lock:
            if self._handle is not None and self._handle.value:
                ok, error = self.pipe.api.raw("CancelSynchronousIo", self._handle.value)
                if not ok and error != 1168:  # no outstanding syscall at this instant
                    self.error = native.NativeError("CancelSynchronousIo", error)


class IsolatedWorker:
    """Synthetic transport facility. It has no resource or routing authority."""

    def __init__(self, executable=None, base_executable=None, *, _fixture=(),
                 _test_fallback=False, _api=None, characterization=None, benchmark=False):
        self.executable = str(Path(executable or sys.executable).resolve())
        self.base_executable = str(Path(base_executable or sys._base_executable).resolve())
        self.directory = Path(__file__).resolve().parent
        self._characterization = characterization
        if benchmark and (characterization is None or characterization.model_id not in (
                              WHISPER_CHARACTERIZATION_MODEL, WHISPER_SMALL_CHARACTERIZATION_MODEL)
                          or _fixture or _test_fallback):
            raise ValueError("benchmark requires the faster-whisper characterization lease")
        small = characterization is not None and characterization.model_id == WHISPER_SMALL_CHARACTERIZATION_MODEL
        if small and not benchmark:
            raise ValueError("small characterization requires the benchmark protocol")
        self._version = wire.CHARACTERIZATION_VERSION if characterization is not None else wire.VERSION
        mode = ("--characterization",) if characterization is not None else ()
        if benchmark:
            self._version, mode = wire.BENCHMARK_VERSION, ("--benchmark",)
        self._audio_lock = threading.Lock()
        entrypoint = self.directory / "worker.py"
        if small:
            entrypoint = self.directory.parents[1] / "benchmarks" / "stt_characterization" / "small_profile.py"
        self.argv = ("-I", "-B", "-u", str(entrypoint), *mode, *_fixture)
        self._api, self._test_fallback = _api, _test_fallback
        self._cv = threading.Condition()
        self._state = State.NEW
        self._id = 0
        self._instance = uuid.uuid4().bytes
        self._out = deque()
        self._pending = None
        self._job = None
        self._lanes = []
        self._supervisor = None
        self._guard = None
        self._failure = None
        self._grace_error = None
        self._grace_until = None
        self._cleanup_until = None
        self._ack = False
        self._force = False
        self._cleanup_verified = None
        self._cleanup_errors = []
        self._diagnostics = bytearray()
        self._diagnostic_bytes = 0
        self._exits = {}
        self._close_started = None
        self._stop_mode = None
        self._write_active = False
        self._model_loaded = False
        self._job_peak_commit = None
        self._job_empty = None
        self._characterization_identity = None

    @property
    def launcher_pid(self):
        job = self._job
        return job.root.pid if job is not None and self._cleanup_verified is not True else None

    @property
    def benchmark_instance_id(self):
        return self._instance.hex() if self._version == wire.BENCHMARK_VERSION else None

    def _deadline(self, seconds):
        deadline = time.monotonic() + seconds
        if self._characterization is not None:
            deadline = min(deadline, self._characterization.work_deadline)
        return deadline

    @property
    def state(self):
        with self._cv:
            return self._state

    def start(self):
        with self._cv:
            if self._state is not State.NEW:
                raise Unavailable("worker instance is single use")
            if self._characterization is not None:
                self._characterization.attach(self._instance)
            self._state = State.STARTING
            deadline = self._deadline(STARTUP_S)
            self._guard = native.LaunchGuard(deadline)
            self._supervisor = threading.Thread(
                target=self._run, name="mk37-worker-supervisor", daemon=True,
            )
            self._supervisor.start()
            while self._state is State.STARTING:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._fail(TimeoutError("startup deadline"))
                    break
                self._cv.wait(remaining)
            if self._state is State.READY:
                return
            raise self._failure.exception() if self._failure else Unavailable("startup cancelled")

    def request(self, text):
        return self._operation(wire.Kind.REQUEST, wire.Kind.RESULT, {"op": "echo", "text": text})["text"]

    def ping(self):
        self._operation(wire.Kind.PING, wire.Kind.PONG, {})

    def load_model(self, snapshot, requested):
        with self._cv:
            if self._characterization is None or self._state is not State.READY:
                raise Unavailable("characterization worker is not ready")
            self._characterization.bind(self._instance, requested, self._job.commit_cap)
        return self._operation(wire.Kind.REQUEST, wire.Kind.RESULT,
                               {"op": "LOAD_MODEL", "snapshot": str(snapshot), "requested": requested},
                               LOAD_S)

    def transcribe_fixture(self, digest):
        with self._cv:
            if not self._model_loaded:
                raise Unavailable("characterization model is not loaded")
        return self._operation(wire.Kind.REQUEST, wire.Kind.RESULT,
                               {"op": "TRANSCRIBE_FIXTURE", "fixture": "mk37_phrase_v1", "digest": digest},
                               DECODE_S)

    def transcribe_audio(self, clip_id, pcm, expected_sha256):
        if (self._version != wire.BENCHMARK_VERSION or not self._model_loaded or type(pcm) is not bytes
                or not wire.clip_id_valid(clip_id) or not 0 < len(pcm) <= wire.PCM_LIMIT or len(pcm) % 2):
            raise Unavailable("invalid benchmark audio request")
        if hashlib.sha256(pcm).hexdigest() != expected_sha256:
            raise OperationError("INVALID_AUDIO")
        if not self._audio_lock.acquire(blocking=False):
            raise Unavailable("benchmark clip already active")
        try:
            started = time.monotonic_ns()
            stage_deadline = self._deadline(15)
            def exchange(op, **fields):
                reply = self._operation(wire.Kind.REQUEST, wire.Kind.RESULT,
                    {"op": op, "clip_id": clip_id, **fields}, min(REQUEST_S, stage_deadline - time.monotonic()))
                if reply != {"op": op, "clip_id": clip_id, **({"index": fields["index"]} if "index" in fields else {})}:
                    raise wire.ProtocolError("audio acknowledgement mismatch")

            exchange("BEGIN_AUDIO", sha256=expected_sha256, bytes=len(pcm), rate_hz=wire.PCM_RATE,
                     channels=1, encoding="pcm_s16le")
            for index, start in enumerate(range(0, len(pcm), wire.PCM_CHUNK)):
                exchange("AUDIO_CHUNK", index=index,
                         pcm=base64.b64encode(pcm[start:start + wire.PCM_CHUNK]).decode("ascii"))
            staged = time.monotonic_ns()
            reply = self._operation(wire.Kind.REQUEST, wire.Kind.RESULT,
                {"op": "TRANSCRIBE_AUDIO", "clip_id": clip_id, "sha256": expected_sha256}, DECODE_S)
            if reply["clip_id"] != clip_id or reply["sha256"] != expected_sha256:
                raise wire.ProtocolError("audio result identity mismatch")
            return {**reply, "staging_ns": staged - started, "round_trip_ns": time.monotonic_ns() - staged}
        except (Exception, KeyboardInterrupt):
            if self.state not in (State.FAILED, State.STOPPING, State.STOPPED):
                self.abort("AUDIO_TRANSFER_ABORTED")
            raise
        finally:
            self._audio_lock.release()

    def abort(self, reason):
        """Interrupt characterization without waiting for native inference to return."""
        with self._cv:
            if self._characterization is None:
                raise Unavailable("external revocation is restricted to characterization")
            self._characterization.revoke(reason)
            self._fail(OperationError(reason))

    def _operation(self, kind, response, data, budget=None):
        with self._cv:
            if self._state is not State.READY:
                raise Unavailable(f"worker is {self._state.value}")
            if self._characterization is not None and self._characterization.revoked:
                raise Unavailable("characterization has been revoked")
            # Preserve the v1 injectable request deadline used by its regression tests.
            deadline = self._deadline(REQUEST_S if budget is None else budget)
            if time.monotonic() >= deadline:
                self._fail(TimeoutError("request deadline"))
                raise self._failure.exception()
            ticket = self._send(kind, response, data, deadline)
            self._state = State.BUSY
            while not ticket.done:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._fail(TimeoutError("request deadline"))
                    break
                self._cv.wait(remaining)
            if ticket.error is not None:
                raise ticket.error.exception()
            if self._version == wire.BENCHMARK_VERSION and data.get("op") == "TRANSCRIBE_AUDIO":
                return {**ticket.result, "request_id": ticket.request_id}
            return ticket.result

    def _send(self, kind, response, data, deadline):
        request_id = 0 if kind is wire.Kind.HELLO else self._id + 1
        if request_id > wire.MAX_ID:
            self._fail(wire.ProtocolError("request ID space exhausted"))
            raise self._failure.exception()
        encoded = wire.encode(wire.Frame(kind, request_id, self._instance, data, self._version))
        if request_id:
            self._id = request_id
        ticket = Ticket(request_id, response, deadline)
        if self._version in (wire.CHARACTERIZATION_VERSION, wire.BENCHMARK_VERSION):
            ticket.operation = data.get("op")
        self._pending = ticket
        self._out.append(encoded)
        self._cv.notify_all()
        return ticket

    def _remember_cleanup_error(self, error):
        self._cleanup_errors.append(str(error))

    def _fail(self, error):
        # Caller holds the condition. Failure is terminal even if cleanup takes longer.
        if self._state not in (State.FAILED, State.STOPPED):
            starting = self._state is State.STARTING
            self._state = State.FAILED
            self._failure = Failure.capture(error)
            self._out.clear()
            if self._pending:
                self._pending.finish(error=self._failure)
                self._pending = None
            self._cleanup_until = self._cleanup_until or time.monotonic() + CLEANUP_S
            if self._characterization is not None:
                self._cleanup_until = min(self._cleanup_until, self._characterization.deadline)
            if starting:
                try:
                    self._guard.cancel()
                except Exception as exc:
                    self._remember_cleanup_error(exc)
            self._cv.notify_all()

    def _broken(self, error):
        with self._cv:
            if self._state is State.STOPPING:
                if not self._ack and self._grace_error is None:
                    self._grace_error = Failure.capture(error)
                    self._cv.notify_all()
            else:
                self._fail(error)

    def _receive(self, frame):
        with self._cv:
            if self._state in (State.FAILED, State.STOPPED):
                return
            ticket = self._pending
            try:
                if ticket is None or frame.instance != self._instance or frame.request_id != ticket.request_id:
                    raise wire.ProtocolError("unexpected, duplicate or stale response")
                if time.monotonic() >= ticket.deadline:
                    raise TimeoutError("response arrived after deadline")
                if frame.version != self._version:
                    raise wire.ProtocolError("response has unsupported protocol version")
                wire.validate(frame)
                error = None
                if frame.kind is wire.Kind.ERROR:
                    code = frame.payload["code"]
                    if frame.payload["fatal"] or ticket.expected is not wire.Kind.RESULT:
                        if self._characterization is not None and frame.payload["fatal"]:
                            raise OperationError(code)
                        raise wire.ProtocolError(code)
                    error = Failure.capture(OperationError(code))
                elif frame.kind is not ticket.expected:
                    raise wire.ProtocolError("unexpected response type")
                elif ticket.operation is not None and frame.payload.get("op") != ticket.operation:
                    raise wire.ProtocolError("unexpected characterization operation")
                if ticket.operation == "LOAD_MODEL" and error is None and self._state is State.BUSY:
                    self._model_loaded = True
                if frame.kind is wire.Kind.ACK:
                    self._ack = True
                ticket.finish(frame.payload, error)
                self._pending = None
                if self._state is State.BUSY:
                    self._state = State.READY
                self._cv.notify_all()
            except Exception as exc:
                self._broken(exc)

    def _read(self, lane):
        decoder = wire.Decoder(self._version)
        while not lane.cancelled.is_set():
            data = lane.pipe.api.read(lane.pipe.value, wire.READ_SIZE)
            if not data:
                decoder.eof()
                self._broken(EOFError("protocol pipe closed"))
                return
            for frame in decoder.feed(data):
                self._receive(frame)

    def _write(self, lane):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._out or lane.cancelled.is_set())
                if lane.cancelled.is_set():
                    return
                data = self._out.popleft()
                self._write_active = True
            try:
                while data and not lane.cancelled.is_set():
                    data = data[lane.pipe.api.write(lane.pipe.value, data):]
            finally:
                with self._cv:
                    self._write_active = False
                    self._cv.notify_all()

    def _drain(self, lane):
        while not lane.cancelled.is_set():
            data = lane.pipe.api.read(lane.pipe.value, wire.READ_SIZE)
            if not data:
                return
            with self._cv:
                self._diagnostic_bytes += len(data)
                remaining = DIAGNOSTIC_LIMIT - len(self._diagnostics)
                self._diagnostics.extend(data[:remaining])
                self._cv.notify_all()

    def _run(self):
        try:
            options = {"api": self._api, "_test_fallback": self._test_fallback}
            if self._characterization is not None:
                options["commit_cap"] = self._characterization.budget
            self._job = native.launch(self.executable, self.argv, self.directory, self._guard, **options)
            self._handshake()
            self._serve()
        except Exception as exc:
            with self._cv:
                if isinstance(exc, native.CleanupError):
                    self._remember_cleanup_error(exc)
                if self._state is not State.STOPPING:
                    self._fail(exc)
                elif self._grace_error is None:
                    self._grace_error = Failure.capture(exc)
        finally:
            self._teardown()

    def _handshake(self):
        with self._cv:
            self._guard.check()
            if self._state is not State.STARTING:
                return
            for name, pipe, operation in (
                ("reader", self._job.stdout, self._read),
                ("writer", self._job.stdin, self._write),
                ("diagnostic", self._job.stderr, self._drain),
            ):
                lane = PipeLane(name, pipe, operation, self._broken)
                lane.thread.start()
                self._lanes.append(lane)
            ticket = self._send(wire.Kind.HELLO, wire.Kind.READY, {}, self._guard.deadline)
            self._wait_supervisor(lambda: ticket.done or self._state is not State.STARTING, ticket.deadline)
            if self._state is not State.STARTING:
                return
            if not ticket.done:
                raise TimeoutError("handshake deadline")
        worker_identity = self._job.verify_worker(ticket.result["pid"], self.base_executable)
        if self._characterization is not None:
            ids = self._job.track_inventory(self._guard.deadline)
            self._characterization_identity = {
                "launcher": self._job.root.identity(), "interpreter": worker_identity,
                "job_pids_at_ready": ids, "job_flags": self._job.flags,
                "verified_commit_limit_bytes": self._job.commit_cap,
                "native_command_line": self._job.command,
            }
        with self._cv:
            self._guard.check()
            if self._state is State.STARTING:
                self._state = State.READY
                self._cv.notify_all()

    def _wait_supervisor(self, condition, deadline):
        # Caller holds the condition. Poll retained process handles as well
        # as the channel because the venv launcher can retain pipe aliases.
        while not condition():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self._job.root.ended() or (self._job.worker and self._job.worker.ended()):
                raise EOFError("launcher or worker exited")
            self._cv.wait(min(_POLL_S, remaining))

    def _serve(self):
        with self._cv:
            while self._state in (State.READY, State.BUSY):
                if self._pending and time.monotonic() >= self._pending.deadline:
                    self._fail(TimeoutError("request deadline"))
                    return
                if self._job.root.ended() or self._job.worker.ended():
                    raise EOFError("launcher or worker exited")
                self._cv.wait(_POLL_S)

    def stop(self, *, _test_force=False):
        with self._cv:
            if self._state is State.NEW:
                self._state = State.STOPPED
                self._cleanup_verified = True
                return True
            if self._state in (State.STARTING, State.READY, State.BUSY):
                starting = self._state is State.STARTING
                self._state = State.STOPPING
                self._force = starting or _test_force
                now = time.monotonic()
                self._grace_until = now + (0 if self._force else GRACE_S)
                self._cleanup_until = self._grace_until + CLEANUP_S
                if self._characterization is not None:
                    self._cleanup_until = min(self._cleanup_until, self._characterization.deadline)
                    self._grace_until = min(self._grace_until, self._cleanup_until - CLEANUP_S)
                if starting:
                    try:
                        self._guard.cancel()
                    except Exception as exc:
                        self._remember_cleanup_error(exc)
                if self._pending:
                    self._pending.finish(error=Failure.capture(Unavailable("operation cancelled by shutdown")))
                self._cv.notify_all()
            deadline = self._cleanup_until or time.monotonic() + CLEANUP_S
        return self.join(max(0.0, deadline - time.monotonic()))

    def join(self, timeout_s):
        thread = self._supervisor
        if thread is not None:
            thread.join(max(0.0, timeout_s))
            if thread.is_alive():
                with self._cv:
                    if self._state is State.STOPPING and time.monotonic() >= self._cleanup_until:
                        self._fail(TimeoutError("supervisor cleanup deadline"))
                return False
        with self._cv:
            return self._cleanup_verified is True

    def _graceful(self):
        with self._cv:
            deadline = self._grace_until
            self._wait_supervisor(
                lambda: self._grace_error is not None or self._state is State.FAILED
                or (self._pending is None and not self._out and not self._write_active),
                deadline,
            )
            if self._grace_error or self._state is State.FAILED or time.monotonic() >= deadline:
                return False
            ticket = self._send(wire.Kind.SHUTDOWN, wire.Kind.ACK, {}, deadline)
            # ACK and EOF can arrive while the process is exiting. A process
            # signal here is only conclusive after the reader processes ACK.
            while not ticket.done and self._grace_error is None and self._state is not State.FAILED:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cv.wait(remaining)
            if not self._ack:
                return False
        return all(process.ended(deadline) for process in self._job.processes.values())

    def _teardown(self):
        job = self._job
        errors = []
        graceful = False
        if job is not None:
            try:
                job.track_inventory(self._cleanup_until or time.monotonic() + CLEANUP_S)
                if self._state is State.STOPPING and not self._force and job.worker:
                    graceful = self._graceful()
                    if not graceful and self._grace_error is None:
                        self._grace_error = Failure.capture(TimeoutError("graceful shutdown deadline"))
            except Exception as exc:
                errors.append(exc)
            deadline = min(self._cleanup_until or float("inf"), time.monotonic() + CLEANUP_S)
            if self._characterization is not None and time.monotonic() >= deadline:
                # Late native returns still owe cleanup. The result separately
                # records the missed lease deadline.
                deadline = time.monotonic() + CLEANUP_S
            self._stop_mode = "graceful" if graceful else "forced"
            try:
                if self._characterization is not None:
                    if not graceful:
                        job.api.checked("TerminateJobObject", job.job.value, 94)
                    while job.api.members(job.job.value):
                        if time.monotonic() >= deadline:
                            raise native.CleanupError("characterization job inventory did not empty")
                        time.sleep(_POLL_S)
                    self._job_empty = True
                    limits, _flags = native._read_limits(job.api, job.job.value)
                    self._job_peak_commit = limits.peak_job_mem
            except Exception as exc:
                errors.append(exc)
            try:
                self._close_started = time.monotonic()
                job.job.close()
            except Exception as exc:
                errors.append(exc)
            self._close_lanes(deadline, errors)
            for process in job.processes.values():
                try:
                    if not process.ended(deadline):
                        raise native.CleanupError(f"process {process.pid} exit not verified")
                    self._exits[process.pid] = {"exit_code": process.exit_code(),
                                                "observed_monotonic": time.monotonic()}
                except Exception as exc:
                    errors.append(exc)
                finally:
                    try:
                        process.handle.close()
                    except Exception as exc:
                        errors.append(exc)
            for handle in (job.stdin, job.stdout, job.stderr, job.job):
                if any(lane.pipe is handle and lane.thread.is_alive() for lane in self._lanes):
                    continue
                try:
                    handle.close()
                except Exception as exc:
                    errors.append(exc)
        with self._cv:
            for error in errors:
                self._remember_cleanup_error(error)
            self._cleanup_verified = not self._cleanup_errors
            if self._cleanup_verified and self._characterization is not None:
                self._characterization.attest_cleanup(self._instance)
            if not self._cleanup_verified:
                self._state = State.FAILED
            elif self._state is State.STOPPING:
                self._state = State.STOPPED
            self._cv.notify_all()

    def _close_lanes(self, deadline, errors):
        # Reissue cancellation until the bounded join succeeds. This covers
        # a thread entering its syscall immediately after the first cancel.
        for lane in self._lanes:
            lane.cancelled.set()
        with self._cv:
            self._cv.notify_all()
        for lane in self._lanes:
            while lane.thread.is_alive() and time.monotonic() < deadline:
                lane.cancel()
                lane.thread.join(max(0.0, min(_POLL_S, deadline - time.monotonic())))
            if lane.thread.is_alive():
                errors.append(native.CleanupError(f"{lane.thread.name} did not join"))
            if lane.error:
                errors.append(lane.error)

    def inspect_job(self):
        """Evidence snapshot for the saved harness while its owned tree is alive."""
        with self._cv:
            if self._state is not State.READY:
                raise Unavailable("inspect only a ready job")
            job = self._job
            ids = job.track_inventory(time.monotonic() + 1)
            identities = []
            for pid in ids:
                process = job.processes[pid]
                identities.append({
                    **process.identity(), "parent_pid": job.api.parent_pid(pid),
                    "is_member": job.api.is_member(process.handle.value, job.job.value),
                    "alive": not process.ended(),
                })
            return {"mode": job.mode, "launcher_pid": job.root.pid, "worker_pid": job.worker.pid,
                    "job_flags": job.flags, "assigned": len(ids), "returned": len(ids),
                    "processes": identities, "job_commit_limit_bytes": job.commit_cap}

    def snapshot(self):
        with self._cv:
            return {"state": self._state.value,
                    "failure": self._failure.detail if self._failure else None,
                    "shutdown_error": self._grace_error.detail if self._grace_error else None,
                    "cleanup_verified": self._cleanup_verified,
                    "cleanup_errors": list(self._cleanup_errors), "stop_mode": self._stop_mode,
                    "job_empty_verified": self._job_empty, "job_peak_commit_bytes": self._job_peak_commit,
                    "characterization_identity": self._characterization_identity,
                    "close_monotonic": self._close_started, "exits": dict(self._exits),
                    "diagnostics": self._diagnostics.decode("ascii", "replace"),
                    "diagnostic_bytes": self._diagnostic_bytes,
                    "io_threads_alive": sum(lane.thread.is_alive() for lane in self._lanes)}
