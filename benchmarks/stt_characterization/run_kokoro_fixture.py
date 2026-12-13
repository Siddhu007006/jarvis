"""One owner-authorized, offline Isabella audition under a characterization lease."""

from __future__ import annotations

import argparse
import base64
from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import mmap
import os
from pathlib import Path
import struct
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve()
RESOURCES = ROOT / "resources"
EVIDENCE = ROOT / "jarvis_evidence" / "B2B_1B"
sys.path.insert(0, str(ROOT))

from benchmarks.stt_characterization.run_smoke import Blocked, SafetySampler, Watchdog, exclusive_smoke
from core.isolated_worker import lifecycle, protocol as wire
from core.resource_manager import (
    CHARACTERIZATION_MAX_COMMIT, KOKORO_CHARACTERIZATION_MODEL, get_resource_manager,
)

VOICE = "bf_isabella"
LANGUAGE = "en-gb"
SPEED = 1.0
SENTENCE = "The blue lantern is on the table."
SOURCE_RATE = 24_000
RATE = 16_000
MAX_BYTES = 3 * RATE * 2
PROVIDER = "CPUExecutionProvider"
ASSETS = {
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


class DiagnosticError(RuntimeError):
    pass


class AuditionWorker(lifecycle.IsolatedWorker):
    def __init__(self, lease):
        if lease.model_id != KOKORO_CHARACTERIZATION_MODEL:
            raise ValueError("Kokoro characterization lease required")
        super().__init__(characterization=lease)
        self.argv = ("-I", "-B", "-u", str(SCRIPT), "--worker")


def digest(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def request_contract():
    assets = {}
    for name, expected in ASSETS.items():
        path = RESOURCES / name
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
            after = os.fstat(stream.fileno())
        identity = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        current = path.stat()
        if (sha256 != expected
                or identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or identity != (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)):
            raise DiagnosticError("ASSET_MISMATCH")
        assets[name] = {"sha256": sha256, "bytes": before.st_size, "identity": list(identity)}
    return {
        "schema": "mk37-kokoro-isabella-v1", "model_id": KOKORO_CHARACTERIZATION_MODEL,
        "assets": assets, "sentence": SENTENCE, "voice": VOICE, "language": LANGUAGE, "speed": SPEED,
        "provider": PROVIDER, "intra_threads": 1, "inter_threads": 1, "execution_mode": "sequential",
        "source_rate_hz": SOURCE_RATE, "output_rate_hz": RATE, "encoding": "pcm_s16le", "channels": 1,
        "resampling": "scipy.signal.resample_poly(2, 3), default Kaiser window",
        "pcm_conversion": "multiply by 32768, round to nearest even, reject clipping",
        "packages": {name: version(name) for name in (
            "kokoro-onnx", "onnxruntime", "phonemizer", "espeakng-loader", "numpy", "scipy",
        )},
    }


def pcm_metadata(pcm):
    if not 0 < len(pcm) <= MAX_BYTES or len(pcm) % 2:
        raise DiagnosticError("INVALID_PCM_LENGTH")
    samples = [sample for sample, in struct.iter_unpack("<h", pcm)]
    low, high = min(samples), max(samples)
    if low == -32768 or high == 32767:
        raise DiagnosticError("PCM_CLIPPING")
    peak = max(-low, high)
    if peak == 0:
        raise DiagnosticError("PCM_SILENT")
    return {"sha256": hashlib.sha256(pcm).hexdigest(), "bytes": len(pcm), "samples": len(pcm) // 2,
            "duration_seconds": len(pcm) / (RATE * 2), "peak_absolute_sample": peak,
            "clipping_rail_samples": 0, "encoding": "pcm_s16le", "rate_hz": RATE, "channels": 1}


def convert_pcm(samples, rate):
    import numpy as np
    from scipy.signal import resample_poly

    if rate != SOURCE_RATE or samples.ndim != 1 or not samples.size:
        raise DiagnosticError("INVALID_KOKORO_AUDIO")
    if samples.size > 3 * SOURCE_RATE:
        raise DiagnosticError("FIXTURE_TOO_LONG")
    if not np.isfinite(samples).all():
        raise DiagnosticError("INVALID_KOKORO_AUDIO")
    if np.max(np.abs(samples)) >= 1.0:
        raise DiagnosticError("PCM_CLIPPING")
    rounded = np.rint(resample_poly(samples, 2, 3) * 32768.0)
    if not np.isfinite(rounded).all() or rounded.min() <= -32768 or rounded.max() >= 32767:
        raise DiagnosticError("PCM_CLIPPING")
    pcm = rounded.astype("<i2").tobytes()
    return pcm, pcm_metadata(pcm)


def audition(snapshot, requested):
    if Path(snapshot) != RESOURCES or digest(request_contract()) != requested:
        raise DiagnosticError("ASSET_MISMATCH")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      DO_NOT_TRACK="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    started = time.monotonic_ns()
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    session = ort.InferenceSession(str(RESOURCES / "kokoro-v1.0.onnx"), sess_options=options,
                                   providers=[PROVIDER])
    providers = session.get_providers()
    actual = session.get_session_options()
    if (providers != [PROVIDER] or actual.intra_op_num_threads != 1 or actual.inter_op_num_threads != 1
            or actual.execution_mode != ort.ExecutionMode.ORT_SEQUENTIAL):
        raise DiagnosticError("RUNTIME_UNSUPPORTED")
    kokoro = Kokoro.from_session(session, str(RESOURCES / "voices-v1.0.bin"))
    if VOICE not in kokoro.get_voices():
        raise DiagnosticError("ASSET_MISMATCH")
    load_elapsed = time.monotonic_ns() - started

    started = time.monotonic_ns()
    samples, rate = kokoro.create(SENTENCE, voice=VOICE, lang=LANGUAGE, speed=SPEED)
    speech_elapsed = time.monotonic_ns() - started
    effective = {"providers": providers, "intra_threads": actual.intra_op_num_threads,
                 "inter_threads": actual.inter_op_num_threads, "execution_mode": "sequential",
                 "source_rate_hz": rate}
    details = {"runtime": effective, "synthesis_elapsed_ns": speech_elapsed,
               "source_samples": samples.size}
    try:
        pcm, metadata = convert_pcm(samples, rate)
    except DiagnosticError as exc:
        details["fixture_error"] = str(exc)
    else:
        details.update(fixture=metadata, pcm_base64=base64.b64encode(pcm).decode("ascii"))
    # The capped transport already binds the lease before LOAD_MODEL. This diagnostic
    # performs its single fixed render in that startup probe and returns it in the
    # bounded result. The STT worker and its protocol operations remain separate.
    return {"op": "LOAD_MODEL", "effective": details, "elapsed_ns": load_elapsed,
            "observed": digest({"requested": requested, "effective": effective})}


def worker_main(handles):
    from core.isolated_worker.worker import stdio, write

    stdio(handles)
    protocol_version = wire.CHARACTERIZATION_VERSION
    decoder = wire.Decoder(protocol_version)
    instance, last_id, attempted = None, 0, False
    while data := os.read(0, wire.READ_SIZE):
        for frame in decoder.feed(data):
            if frame.version != protocol_version:
                raise wire.ProtocolError("unexpected audition protocol version")
            wire.validate(frame)
            if instance is None:
                if frame.kind is not wire.Kind.HELLO:
                    raise wire.ProtocolError("expected audition HELLO")
                instance = frame.instance
                kind, payload = wire.Kind.READY, {"pid": os.getpid()}
            else:
                if frame.instance != instance or frame.request_id <= last_id:
                    raise wire.ProtocolError("unexpected audition sequence")
                last_id = frame.request_id
                if frame.kind is wire.Kind.SHUTDOWN:
                    kind, payload = wire.Kind.ACK, {}
                elif frame.kind is wire.Kind.PING:
                    kind, payload = wire.Kind.PONG, {}
                elif (frame.kind is wire.Kind.REQUEST and not attempted
                      and frame.payload["op"] == "LOAD_MODEL"):
                    attempted = True
                    try:
                        with redirect_stdout(sys.stderr):
                            payload = audition(frame.payload["snapshot"], frame.payload["requested"])
                    except Exception as exc:
                        code = str(exc) if isinstance(exc, DiagnosticError) else "MODEL_LOAD_FAILED"
                        code = code if code in ("ASSET_MISMATCH", "RUNTIME_UNSUPPORTED") else "MODEL_LOAD_FAILED"
                        if isinstance(exc, MemoryError) or getattr(exc, "winerror", None) in (8, 14, 1455):
                            code = "NATIVE_ALLOCATION_FAILED"
                        print(f"Audition error {code} ({type(exc).__name__}): {str(exc)[:1024]}", file=sys.stderr)
                        kind, payload = wire.Kind.ERROR, {"code": code, "fatal": True}
                    else:
                        kind = wire.Kind.RESULT
                else:
                    raise wire.ProtocolError("unsupported or repeated audition operation")
            write(1, wire.encode(wire.Frame(kind, frame.request_id, instance, payload, protocol_version)))
            if kind is wire.Kind.ACK:
                return 0
            if kind is wire.Kind.ERROR:
                return 1
    decoder.eof()
    return 1


def verify_reply(reply, requested, result):
    details = reply["effective"]
    effective = details["runtime"]
    if (effective != {"providers": [PROVIDER], "intra_threads": 1, "inter_threads": 1,
                      "execution_mode": "sequential", "source_rate_hz": SOURCE_RATE}
            or reply["observed"] != digest({"requested": requested, "effective": effective})):
        raise DiagnosticError("RUNTIME_UNSUPPORTED")
    result["synthesis"] = {key: value for key, value in details.items() if key != "pcm_base64"}
    result["synthesis"].update(load_elapsed_ns=reply["elapsed_ns"], observed_fingerprint=reply["observed"])
    if "fixture_error" in details:
        raise DiagnosticError(details["fixture_error"])
    encoded = details["pcm_base64"]
    if not isinstance(encoded, str) or len(encoded) > 4 * (MAX_BYTES // 3):
        raise DiagnosticError("INVALID_PCM_LENGTH")
    pcm = base64.b64decode(encoded, validate=True)
    if pcm_metadata(pcm) != details["fixture"]:
        raise DiagnosticError("PCM_INTEGRITY_MISMATCH")
    return pcm


def characterize(result, contract):
    manager = get_resource_manager()
    requested = digest(contract)
    result.update(requested=contract, requested_fingerprint=requested)
    sampler = SafetySampler(manager)
    lease = worker = watchdog = None
    sampler.thread.start()
    try:
        baseline = sampler.baseline()
        result["baseline"] = [{"monotonic": row.started, "available_mib": row.snapshot.available_mib,
                               "commit_headroom_bytes": row.snapshot.commit_headroom_bytes,
                               "pressure": row.snapshot.pressure.value} for row in baseline]
        decision = manager.request_characterization(
            run_id=result["run_id"], fingerprint=requested, model_id=KOKORO_CHARACTERIZATION_MODEL,
            max_commit_bytes=CHARACTERIZATION_MAX_COMMIT, page_size=mmap.PAGESIZE, baseline=baseline,
        )
        lease = decision.lease
        result["admission"] = {"reason": decision.reason, "ceiling_bytes": CHARACTERIZATION_MAX_COMMIT,
                               "page_size": mmap.PAGESIZE}
        if lease is None:
            raise Blocked(decision.reason)
        result["admission"].update(model_id=lease.model_id, cap_bytes=lease.budget, lease_id=lease.lease_id,
                                   physical_floor_bytes=lease.physical_floor, commit_floor_bytes=lease.commit_floor,
                                   work_deadline=lease.work_deadline, deadline=lease.deadline)
        worker = AuditionWorker(lease)
        watchdog = Watchdog(sampler, lease, worker)
        watchdog.thread.start()
        if watchdog.check():
            raise Blocked(watchdog.reason)
        worker.start()
        if watchdog.check():
            raise Blocked(watchdog.reason)
        pcm = verify_reply(worker.load_model(RESOURCES, requested), requested, result)
    except KeyboardInterrupt:
        if worker is not None:
            worker.abort("CANCELLED")
        raise
    finally:
        verified = worker is None or worker.stop()
        if watchdog is not None:
            watchdog.stop.set()
            watchdog.thread.join(0.5)
            verified = verified and not watchdog.thread.is_alive()
            result["revocation"] = {"reason": lease.revoked, "monotonic": watchdog.revoked_at}
        sampler.stop.set()
        sampler.thread.join(0.5)
        verified = verified and not sampler.thread.is_alive()
        if worker is not None:
            result["worker"] = worker.snapshot()
        if lease is not None:
            result["lease_released"] = lease.finish(cleanup_verified=verified)
            result["lease_finished_monotonic"] = time.monotonic()
            result["active_leases_after"] = manager.active_lease_count
        result["cleanup_verified"] = verified
        if not verified:
            raise DiagnosticError("CLEANUP_UNVERIFIED")
    if lease.revoked:
        raise DiagnosticError(lease.revoked)
    if not result["lease_released"] or result["lease_finished_monotonic"] >= lease.deadline:
        raise DiagnosticError("LEASE_DEADLINE_OR_UNRELEASED")
    if (result["worker"]["job_empty_verified"] is not True or result["worker"]["io_threads_alive"]
            or not result["worker"]["job_peak_commit_bytes"]):
        raise DiagnosticError("NATIVE_CLEANUP_EVIDENCE_INCOMPLETE")
    return pcm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-jarvis-stopped", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--pipe-handles", nargs=3, type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker and args.pipe_handles and not args.confirm_jarvis_stopped:
        return worker_main(args.pipe_handles)
    if not args.confirm_jarvis_stopped or args.worker or args.pipe_handles:
        parser.error("the diagnostic requires --confirm-jarvis-stopped")

    if not EVIDENCE.is_dir() or EVIDENCE.resolve() != EVIDENCE:
        raise DiagnosticError("EVIDENCE_DIRECTORY_UNAVAILABLE_OR_REDIRECTED")
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-kokoro-isabella-{uuid4().hex[:8]}"
    target = EVIDENCE / run_id
    target.mkdir()
    result = {"run_id": run_id, "command": sys.orig_argv, "python": sys.version}
    exit_code = 1
    try:
        with exclusive_smoke():
            contract = request_contract()
            try:
                pcm = characterize(result, contract)
            finally:
                result["post_execution_assets_verified"] = False
                if request_contract() != contract:
                    raise DiagnosticError("ASSET_MISMATCH")
                result["post_execution_assets_verified"] = True
            with (target / "candidate_pcm.b64").open("xb") as stream:
                stream.write(base64.b64encode(pcm))
        result["status"] = "CANDIDATE_READY_FOR_LISTENING"
        exit_code = 0
    except Blocked as exc:
        result.update(status="BLOCKED", reason=str(exc))
        exit_code = 2
    except (Exception, KeyboardInterrupt) as exc:
        result.update(status="FAIL", reason=f"{type(exc).__name__}: {exc}")
    finally:
        result["exit_code"] = exit_code
        with (target / "results.json").open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
        print(f"{result['status']} {result.get('reason', '')}\n{target}", flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
