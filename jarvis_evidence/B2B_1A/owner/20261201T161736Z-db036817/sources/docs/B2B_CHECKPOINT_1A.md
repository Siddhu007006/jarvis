# MK37 B.2B Checkpoint 1A

The isolated worker runs a synthetic ASCII echo and ping protocol. The package
does not start services at import. Engine, ResourceManager, RuntimeManager,
TaskStore, UTCE and AREI have no new callers or changed interfaces in this
checkpoint. Production STT and model qualification are outside this scope.

## Windows launch and ownership

Invoke the checkpoint via the project's explicit `.venv\Scripts\python.exe`.
The supervisor uses that executable by absolute path, `-I -B -u`, and the
absolute path to `worker.py` as an argument. Its working directory is the
isolated worker package. The worker receives an allowlisted Windows environment
and three diagnostic-only handle identifiers as command arguments for inherited
endpoint deduplication. The venv redirector and runtime images are observed
separately. The expected runtime image is derived from `sys._base_executable`.
Windows may also attach a `conhost.exe` to the venv launch. The harness records
its identity, lineage, exact job membership and exit alongside the worker tree.

The supervisor owns one unnamed, non-inheritable Job Object with
`KILL_ON_JOB_CLOSE` and no breakaway flags. Both creation paths start suspended.
The primary path sets `JOB_LIST` at creation. The fallback is a test-only choice
and explicitly assigns the suspended process. Both use `STARTF_USESTDHANDLES`
and `HANDLE_LIST` with only the three child pipe endpoints. Parent endpoints
stay non-inheritable. The launch checks exact-job membership and the effective
job policy before resuming. It requires the previous suspend count to be one.
The fallback has a crash window before assignment. No errors trigger it
automatically.

The venv launcher may forward duplicate and original standard handles. The
worker disables standard-handle inheritance and checks object identity before
closing any forwarded aliases. Concurrent launches in the same owner must
coordinate or restrict inheritance themselves. The worker's allowlist applies
to its creation call. A caller issuing an unrelated broad-inheritance call in
the same parent process is outside the qualified boundary.

After the handshake, the supervisor independently checks the worker PID using
its process handle, image, creation time, lineage to the launcher, liveness,
and exact-job membership. The 128-bit instance identifier correlates one
launch. The operating-system pipe handle isolation provides transport privacy.

## Protocol v1

Each frame starts with unsigned big-endian uint32 body length. The body is
`version:uint8, type:uint8, id:uint64 big-endian, instance:16 bytes, JSON`.
The body header is 26 bytes and JSON UTF-8 is at most 262,144 bytes. Body
lengths 28 through 262,170 inclusive are valid. Reject the prefix before
reading an out-of-range body. Decode split and coalesced frames incrementally.
Reject invalid UTF-8, malformed JSON, non-finite numbers, duplicate keys,
unknown types, invalid schemas and mid-frame EOF. The serializer checks the
encoded byte size after escaping as well as the logical text bound.

| Code | Message | Direction and payload |
| --- | --- | --- |
| 1 | HELLO | Parent to worker, id 0, empty object |
| 2 | READY | Worker to parent, id 0, positive integer `pid` |
| 3 | REQUEST | Parent to worker, `op: "echo"`, `text`: ASCII up to 131,072 characters |
| 4 | RESULT | Worker to parent, echoed `text` |
| 5 | ERROR | Worker to parent, `code` and boolean `fatal` |
| 6, 7 | PING, PONG | Parent to worker and reply, empty object |
| 8, 9 | SHUTDOWN, ACK | Parent to worker and reply, empty object |

All subsequent requests carry monotonically increasing IDs starting at 1,
without wrap or reuse. One REQUEST or PING may be outstanding. Replies must
match the outstanding instance, ID and type. Recoverable `INVALID_REQUEST`
and `UNSUPPORTED_OPERATION` address a correctly framed request. A parseable
unsupported HELLO version receives fatal `UNSUPPORTED_VERSION` in version 1.
Other fatal protocol errors may send `PROTOCOL_ERROR` when correlation is
available or close the channel. Version and sequence checks occur before
executing a request.

## Lifecycle and deadlines

`NEW → STARTING → READY ↔ BUSY → STOPPING → STOPPED`. Stop may interrupt
startup or an active request. A fatal error enters terminal `FAILED`.
Instances are single use. The condition lock arbitrates reply, timeout and
shutdown. A busy caller is resolved once as cancelled when shutdown wins.
The supervisor may drain a correlated in-flight response within the graceful
budget before writing SHUTDOWN. ACK is followed by verified process exit.
Forced cleanup closes the authoritative job and waits on retained process
handles. A cleanup failure leaves the instance failed.

| Phase | Monotonic budget |
| --- | ---: |
| Create, resume, handshake and identity verification | 15 s |
| Request or PING write and reply combined | 5 s |
| Graceful shutdown, including process exit | 3 s |
| Forced cleanup and I/O joins | 5 s |

A caller timeout revokes the instance even if a native call has not returned.
The supervisor retains responsibility for acquired handles. It checks launch
cancellation after acquisition stages, before resume, and before publication
of READY. During an outstanding resume, cancellation can close the launch
job. The bootstrap worker waits for HELLO before doing work. Dedicated owning
threads handle synchronous pipe reads, writes, and diagnostics. Teardown
cancels pending I/O and retries within the join deadline to cover the race
between issuing cancellation and entering the syscall. An I/O owner closes
its pipe after leaving the operation. Diagnostics are drained continuously
with 64 KiB retained. Cleanup indicates whether native exits and thread joins
were confirmed.

## Reproduction

From the repository root, with bytecode disabled and the existing PowerShell
and Python permissions:

```powershell
& '.\.venv\Scripts\python.exe' -I -B '.\benchmarks\isolated_worker_acceptance\run_acceptance.py' --mode focused
& '.\.venv\Scripts\python.exe' -I -B '.\benchmarks\isolated_worker_acceptance\run_acceptance.py' --mode codex
```

In independent standalone PowerShell, pass the reviewed Codex run's
`source-manifest.json` to the same harness with `--mode owner --expected-sources`.
The owner invocation compares the before and after source hashes from Codex
against the current exact sources before running cases. The owner retains the
trusted evidence outside the live repository and separately runs the
approved preflight v4 and registry comparison. Even when local A12 Git and
source checks pass, the harness marks the owner-controlled part of A12 pending.

The harness saves the exercised sources, hashes, raw console output and
case results in the approved evidence subtree. The repetitions run in a
dedicated process. Three warm-up cycles precede 25 successful cycles and
25 injected-failure cycles. Every measured cycle must return to the same
native handle and thread counts and leave no owned worker threads.
