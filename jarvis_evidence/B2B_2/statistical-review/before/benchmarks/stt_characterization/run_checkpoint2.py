"""Standalone checkpoint 2 runner with private hypotheses and content-free evidence."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import mmap
from pathlib import Path
import random
import re
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from benchmarks.stt_characterization import checkpoint2_corpus as corpus, checkpoint2_metrics as metrics
from benchmarks.stt_characterization.run_smoke import Blocked, SafetySampler, Watchdog, exclusive_smoke
from core.isolated_worker import lifecycle, whisper_characterization as whisper
from core.resource_manager import CHARACTERIZATION_MAX_COMMIT, get_resource_manager
from core.telemetry import ResourceTelemetry


EVIDENCE = ROOT / "jarvis_evidence" / "B2B_2"
MODEL_ASSETS = {
    "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
    "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}
STAGE_AND_DECODE_S = 15 + lifecycle.DECODE_S
SOURCES = [Path(__file__).relative_to(ROOT).as_posix(),
           "benchmarks/stt_characterization/checkpoint2_metrics.py", "benchmarks/stt_characterization/checkpoint2_corpus.py",
           "benchmarks/stt_characterization/run_smoke.py", "core/resource_manager.py", "core/telemetry.py",
           *(f"core/isolated_worker/{name}.py" for name in ("containment", "protocol", "worker", "lifecycle", "whisper_characterization"))]


def model_contract():
    snapshot = whisper.cache_snapshot()
    data, identities = whisper.requested(snapshot, benchmark=True)
    if {name: row["sha256"] for name, row in data["assets"].items()} != MODEL_ASSETS:
        raise Blocked("ASSET_MISMATCH")
    return snapshot, data, identities, whisper.digest(data)


def json_file(path, data):
    with path.open("xb") as stream:
        stream.write(metrics.canonical(data) + b"\n")


def append(stream, row):
    stream.write(metrics.canonical(row) + b"\n")
    stream.flush()


def schedule(development, heldout):
    config = metrics.CONTRACT
    rng = random.Random(config["seed"])
    ordered = config["conditions"].copy()
    rng.shuffle(ordered)
    sessions = []
    for condition in ordered:
        noise, temperature = condition.split("/")
        clips = [x["clip_id"] for x in heldout if x["condition"] == noise]
        warmups = [x["clip_id"] for x in development if x["condition"] == noise]
        if not clips or not warmups:
            raise ValueError("each condition needs held-out and development clips")
        count = config["trials_per_condition"]
        repeats = []
        while len(repeats) < count:
            block = clips.copy()
            rng.shuffle(block)
            repeats.extend(block)
        attempts, seen = [], set()
        for index, clip_id in enumerate(repeats[:count], 1):
            attempts.append({"attempt_id": f"{noise}-{temperature}-{index:03}", "clip_id": clip_id,
                             "condition": condition, "warmup": False,
                             "wer_primary": temperature == "warm" and clip_id not in seen})
            seen.add(clip_id)
        group_size = config["warm_group_max"] if temperature == "warm" else 1
        for start in range(0, count, group_size):
            group = attempts[start:start + group_size]
            session_id = group[0]["attempt_id"]
            if temperature == "warm":
                group.insert(0, {"attempt_id": session_id + "-warmup", "clip_id": rng.choice(warmups),
                                 "condition": condition, "warmup": True, "wer_primary": False})
            sessions.append({"session_id": session_id, "attempts": group})
    return sessions


class EvidenceSampler:
    def __init__(self, path):
        self.worker = None
        self.phase = "baseline"
        self.stop = threading.Event()
        self.error = None
        self.exit_verified = False
        self.samples = self.live_samples = 0
        self.peaks = {"private_bytes": None, "working_set_bytes": None}
        self.thread = threading.Thread(target=self.collect, args=(path,), daemon=True)

    def collect(self, path):
        collector = None
        try:
            collector = ResourceTelemetry()
            with path.open("xb") as stream:
                while True:
                    stopped = self.stop.is_set()
                    worker = self.worker
                    collector.jarvis_pid = None if worker is None or (stopped and self.exit_verified) else worker.launcher_pid
                    row = collector.sample()
                    tree = row["jarvis"]
                    if any(process["private_bytes"] is None for process in tree["processes"]):
                        tree["private_bytes"] = None
                    if tree["process_count"]:
                        self.live_samples += 1
                        for key, previous in self.peaks.items():
                            if tree[key] is not None:
                                self.peaks[key] = tree[key] if previous is None else max(previous, tree[key])
                    system = row["system"]
                    limit, committed = system["commit_limit_bytes"], system["commit_charge_bytes"]
                    system["commit_headroom_bytes"] = None if limit is None or committed is None else limit - committed
                    phase = ("post_exit" if self.exit_verified else "cleanup_unverified") if stopped else self.phase
                    append(stream, {"phase": phase,
                                    "monotonic_ns": time.monotonic_ns(), **row})
                    self.samples += 1
                    if stopped:
                        return
                    self.stop.wait(1.0)
        except Exception as exc:
            self.error = type(exc).__name__
        finally:
            if collector is not None:
                collector.close()


def public_attempt(attempt, status, started=None, timings=None):
    row = {key: attempt[key] for key in ("attempt_id", "clip_id", "condition", "warmup", "wer_primary")}
    row["status"] = status
    if started is not None:
        row.update(started_ns=started, parent_attempt_ns=time.monotonic_ns() - started)
    if timings is not None:
        for key in ("elapsed_ns", "decode_ns", "integrity_ns", "input_validation_ns", "staging_ns", "round_trip_ns",
                    "request_id"):
            row[key] = timings[key]
    return row


def failure_status(exc, lease, phase):
    if isinstance(exc, KeyboardInterrupt):
        return "CANCELLED"
    reason = lease.revoked if lease is not None else None
    if reason in ("PRESSURE_REVOKED", "STALE_SAFETY_SAMPLE", "INVALID_SAFETY_SAMPLE"):
        return "PRESSURE_REVOKED"
    if isinstance(exc, TimeoutError) or reason == "LEASE_DEADLINE":
        return "TIMEOUT"
    code = str(exc)
    if code == "ASSET_MISMATCH":
        return code
    if code == "NATIVE_ALLOCATION_FAILED":
        return "ALLOCATION_FAILED"
    if code == "DECODE_FAILED":
        return code
    if isinstance(exc, Blocked) and lease is None:
        return "ADMISSION_DENIED"
    return "TRANSFER_FAILED" if phase == "decode" else "LOAD_FAILED"


def verified_snapshot(worker):
    snapshot = worker.snapshot()
    identity = snapshot["characterization_identity"] or {}
    return {key: snapshot[key] for key in ("state", "stop_mode", "cleanup_verified", "job_empty_verified",
                                          "job_peak_commit_bytes", "io_threads_alive", "exits")} | {
        "instance_id": worker.benchmark_instance_id,
        "launcher_pid": identity.get("launcher", {}).get("pid"),
        "worker_pid": identity.get("interpreter", {}).get("pid"),
        "job_flags": identity.get("job_flags"), "job_pids_at_ready": identity.get("job_pids_at_ready"),
        "verified_commit_limit_bytes": identity.get("verified_commit_limit_bytes"),
    }


def run_session(session, entries, root, evidence, contract, manager, emit, private):
    snapshot, original, identities, requested = contract
    session_id = session["session_id"]
    report = {"session_id": session_id, "condition": session["attempts"][0]["condition"],
              "requested": requested, "cache_status": "FILESYSTEM_CACHE_UNVERIFIED"}
    safety = SafetySampler(manager)
    observations = EvidenceSampler(evidence / (session_id + "-samples.jsonl"))
    lease = worker = watchdog = None
    emitted = 0
    active = None
    phase = "baseline"
    stopped = False
    safety.thread.start()
    observations.thread.start()
    try:
        baseline = safety.baseline()
        report["baseline"] = [{"monotonic": s.started, "available_mib": s.snapshot.available_mib,
                               "pressure": s.snapshot.pressure.value,
                               "commit_headroom_bytes": s.snapshot.commit_headroom_bytes} for s in baseline]
        decision = manager.request_characterization(run_id=session_id, fingerprint=requested,
                    max_commit_bytes=CHARACTERIZATION_MAX_COMMIT, page_size=mmap.PAGESIZE, baseline=baseline)
        report["admission"] = decision.reason
        lease = decision.lease
        if lease is None:
            raise Blocked(decision.reason)
        report.update(lease_id=lease.lease_id, cap_bytes=lease.budget, physical_floor=lease.physical_floor,
                      commit_floor=lease.commit_floor, deadline=lease.deadline)
        worker = lifecycle.IsolatedWorker(characterization=lease, benchmark=True)
        observations.worker = worker
        watchdog = Watchdog(safety, lease, worker)
        watchdog.thread.start()
        if watchdog.check():
            raise Blocked(watchdog.reason)
        observations.phase = phase = "startup"
        now = time.monotonic_ns()
        worker.start()
        report["launch_to_ready_ns"] = time.monotonic_ns() - now
        if watchdog.check():
            raise Blocked(watchdog.reason)
        observations.phase = phase = "load"
        now = time.monotonic_ns()
        loaded = worker.load_model(snapshot, requested)
        report["load_round_trip_ns"] = time.monotonic_ns() - now
        effective = loaded["effective"]
        expected = {"device": "cpu", "device_index": [0], "num_workers": 1, "sampling_rate": 16000}
        if (any(effective.get(key) != value for key, value in expected.items())
                or effective.get("compute_type") not in ("int8", "int8_float32")
                or whisper.observed_fingerprint(requested, effective, benchmark=True) != loaded["observed"]):
            raise Blocked("RUNTIME_UNSUPPORTED")
        report.update(effective=effective, observed=loaded["observed"], load_ns=loaded["elapsed_ns"])
        observations.phase = phase = "decode"
        for attempt in session["attempts"]:
            if watchdog.check():
                raise Blocked(watchdog.reason)
            if lease.work_deadline - time.monotonic() < STAGE_AND_DECODE_S:
                report["remaining_reason"] = "LEASE_WINDOW_TOO_SHORT"
                break
            active = attempt, time.monotonic_ns()
            entry = entries[attempt["clip_id"]]
            pcm = corpus.read_clip(root / entry["split"], entry)
            response = worker.transcribe_audio(entry["clip_id"], pcm, entry["pcm_sha256"])
            del pcm
            if watchdog.check():
                raise Blocked(watchdog.reason)
            if attempt["wer_primary"]:
                append(private, {"attempt_id": attempt["attempt_id"], "clip_id": entry["clip_id"],
                                 "input_sha256": entry["pcm_sha256"], "text": response["text"]})
            emit(public_attempt(attempt, "OK", active[1], response))
            emitted += 1
            active = None
    except (Exception, KeyboardInterrupt) as exc:
        status = failure_status(exc, lease, phase)
        report.update(failure=status, failure_type=type(exc).__name__)
        stopped = status in ("CANCELLED", "ADMISSION_DENIED", "PRESSURE_REVOKED", "ASSET_MISMATCH") or str(exc) == "RUNTIME_UNSUPPORTED"
        if active is not None:
            emit(public_attempt(active[0], status, active[1]))
            emitted += 1
        elif status == "ADMISSION_DENIED" or phase in ("startup", "load"):
            for attempt in session["attempts"][emitted:]:
                emit(public_attempt(attempt, status))
                emitted += 1
        if worker is not None:
            worker.abort(status)
    finally:
        observations.phase = "cleanup"
        verified = worker is None or worker.stop()
        if watchdog is not None:
            watchdog.stop.set()
            watchdog.thread.join(.5)
            verified = verified and not watchdog.thread.is_alive()
            report["revocation"] = lease.revoked
        safety.stop.set()
        safety.thread.join(.5)
        observations.exit_verified = verified
        observations.stop.set()
        observations.thread.join(min(2, max(0, lease.deadline - time.monotonic())) if lease is not None else 2)
        verified = verified and not safety.thread.is_alive() and not observations.thread.is_alive()
        report.update(cleanup_verified=verified, telemetry_error=observations.error,
                      telemetry_samples=observations.samples, sampled_live=observations.live_samples,
                      sampled_visible_tree_peak=observations.peaks)
        if worker is not None:
            report["worker"] = verified_snapshot(worker)
            verified = verified and (report["worker"]["job_empty_verified"] is True or
                                     report["worker"]["verified_commit_limit_bytes"] is None)
        if lease is not None:
            report["lease_released"] = lease.finish(cleanup_verified=verified)
            report["lease_within_deadline"] = time.monotonic() <= lease.deadline
            if not report["lease_released"] or not report["lease_within_deadline"] or manager.active_lease_count:
                stopped = True
        report["cleanup_verified"] = verified
        for attempt in session["attempts"][emitted:]:
            emit(public_attempt(attempt, "NOT_RUN"))
    if worker is not None and verified:
        try:
            report["assets_verified"] = whisper.requested(snapshot, benchmark=True) == (original, identities)
        except Exception:
            report["assets_verified"] = False
        stopped = stopped or not report["assets_verified"]
        if "observed" in report and not report["worker"]["job_peak_commit_bytes"]:
            report["resource_evidence_incomplete"] = True
            stopped = True
    json_file(evidence / (session_id + "-job.json"), report)
    return stopped or not verified or observations.error is not None, report


def source_hashes():
    return {name: corpus.sha((ROOT / name).read_bytes()) for name in SOURCES}


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(root, approved_model):
    contract = model_contract()
    if approved_model != contract[3]:
        raise Blocked("APPROVED_MODEL_FINGERPRINT_REQUIRED")
    if not EVIDENCE.is_dir() or EVIDENCE.resolve() != EVIDENCE:
        raise Blocked("EVIDENCE_DIRECTORY_UNAVAILABLE")
    dev, held = corpus.load_corpus(root)
    development, heldout = dev["manifest"]["entries"], held["manifest"]["entries"]
    sessions = schedule(development, heldout)
    entries = {e["clip_id"]: {key: value for key, value in e.items() if key not in ("reference", "microphone")} |
               {"split": split} for split, clips in (("development", development), ("heldout", heldout)) for e in clips}
    corpus_ids = [dev["sha256"], held["sha256"]]
    del dev, held, development, heldout
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-checkpoint2-{uuid4().hex[:8]}"
    private_dir = corpus.local_root(root / "runs" / run_id)
    private_dir.mkdir(parents=True)
    target = EVIDENCE / run_id
    target.mkdir()
    before = source_hashes()
    plan = {"run_id": run_id, "contract": metrics.CONTRACT_SHA256, "corpus_manifests": corpus_ids,
            "configuration": contract[1], "requested": contract[3], "sessions": sessions, "sources": before,
            "platform": {"windows_build": sys.getwindowsversion().build, "python": sys.version}}
    json_file(target / "plan.json", plan)
    manager = get_resource_manager()
    halted = False
    ledger = []
    jobs = []
    with (target / "attempts.jsonl").open("xb") as public, (private_dir / "hypotheses.jsonl").open("xb") as private:
        def emit(row):
            append(public, row)
            ledger.append(row)
        for session in sessions:
            if halted:
                for attempt in session["attempts"]:
                    emit(public_attempt(attempt, "NOT_RUN"))
            else:
                halted, job = run_session(session, entries, root, target, contract, manager, emit, private)
                jobs.append(job)
    unchanged = source_hashes() == before
    stats = {condition: metrics.latency_summary([r for r in ledger if r["condition"] == condition and not r["warmup"]],
                                               metrics.CONTRACT["trials_per_condition"])
             for condition in metrics.CONTRACT["conditions"]}
    for condition, summary in stats.items():
        loads = [job["load_ns"] for job in jobs if job["condition"] == condition and "load_ns" in job]
        summary["model_initialization"] = {"count": len(loads), "p50_ns": metrics.percentile(loads, .5),
            "p95_ns": metrics.percentile(loads, .95), "p99_ns": metrics.percentile(loads, .99),
            "max_ns": max(loads, default=None)}
    seal = {"run_id": run_id, "halted": halted, "sources_unchanged": unchanged,
            "plan_sha256": file_hash(target / "plan.json"), "attempts_sha256": file_hash(target / "attempts.jsonl"),
            "private_hypotheses_sha256": file_hash(private_dir / "hypotheses.jsonl"), "latency": stats}
    json_file(target / "run-seal.json", seal)
    print(f"Evidence {target}. Score the sealed run separately.")
    return 2 if halted or not unchanged else 0


def json_lines(path, *, limit):
    data = corpus.bounded_file(path, limit)
    return [json.loads(line) for line in data.splitlines()]


def score(root, run_id):
    if re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-checkpoint2-[0-9a-f]{8}", run_id) is None:
        raise ValueError("invalid run ID")
    target = EVIDENCE / run_id
    private = corpus.local_root(root / "runs" / run_id) / "hypotheses.jsonl"
    plan_file, attempts_file = target / "plan.json", target / "attempts.jsonl"
    plan = corpus.read_json(plan_file)
    sealed_run = corpus.read_json(target / "run-seal.json")
    if (plan["contract"] != metrics.CONTRACT_SHA256 or plan["sources"] != source_hashes()
            or file_hash(plan_file) != sealed_run["plan_sha256"]
            or file_hash(attempts_file) != sealed_run["attempts_sha256"]
            or file_hash(private) != sealed_run["private_hypotheses_sha256"]):
        raise ValueError("run evidence seal differs")
    dev, held = corpus.load_corpus(root)
    if plan["corpus_manifests"] != [dev["sha256"], held["sha256"]]:
        raise ValueError("corpus manifest differs from the sealed run")
    refs = {entry["clip_id"]: entry for entry in held["manifest"]["entries"]}
    attempts = json_lines(attempts_file, limit=4 << 20)
    scheduled = [attempt for session in plan["sessions"] for attempt in session["attempts"]]
    if len(attempts) != len(scheduled) or any(any(row.get(k) != v for k, v in entry.items())
            for row, entry in zip(attempts, scheduled)):
        raise ValueError("attempt ledger differs from the frozen schedule")
    primary = {row["attempt_id"]: row for row in attempts if row["wer_primary"] and row["status"] == "OK"}
    errors, seen = [], set()
    for row in json_lines(private, limit=2 << 20):
        clip_id = row["clip_id"]
        ref = refs[clip_id]
        if (row["attempt_id"] not in primary or primary[row["attempt_id"]]["clip_id"] != clip_id
                or row["input_sha256"] != ref["pcm_sha256"] or clip_id in seen):
            raise ValueError("private hypothesis does not match the predetermined accuracy attempt")
        seen.add(clip_id)
        errors.append({"clip_id": clip_id, "stratum": tuple(ref[k] for k in ("condition", "category", "length")),
                        "errors": metrics.word_errors(ref["reference"], row["text"])})
    scorecard = metrics.accuracy_summary(errors, len(refs))
    breakdown = {}
    for index, key in enumerate(("condition", "category", "length")):
        breakdown[key] = {label: metrics.accuracy_summary([row for row in errors if row["stratum"][index] == label],
            sum(ref[key] == label for ref in refs.values()), bootstrap=False) for label in sorted({r[key] for r in refs.values()})}
    verdicts = [scorecard["verdict"], *(row["verdict"] for row in sealed_run["latency"].values())]
    verdict = "INCONCLUSIVE" if sealed_run["halted"] or not sealed_run["sources_unchanged"] or "INCONCLUSIVE" in verdicts else (
        "TARGET_NOT_MET" if "TARGET_NOT_MET" in verdicts else "TARGET_MET")
    json_file(target / "score.json", {"verdict": verdict, "accuracy": scorecard,
                                      "breakdown": breakdown, "latency": sealed_run["latency"]})
    print(f"{verdict}. Scorecard written to {target / 'score.json'}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("plan", "model-identity", "validate", "run", "score"))
    p.add_argument("--root")
    p.add_argument("--contract")
    p.add_argument("--approved-model")
    p.add_argument("--run-id")
    p.add_argument("--confirm-private-local", action="store_true")
    p.add_argument("--authorize-live", action="store_true")
    p.add_argument("--confirm-jarvis-stopped", action="store_true")
    args = p.parse_args(argv)
    if args.mode == "plan":
        print(json.dumps({"sha256": metrics.CONTRACT_SHA256, "contract": metrics.CONTRACT}, indent=2))
        return 0
    if args.mode == "model-identity":
        _, config, _, digest = model_contract()
        print(json.dumps({"sha256": digest, "configuration": config}, indent=2))
        return 0
    if not args.root or not args.confirm_private_local:
        p.error("supply the private local corpus root and explicit confirmation")
    metrics.require_contract(args.contract)
    root = corpus.local_root(args.root)
    if args.mode == "validate":
        dev, held = corpus.load_corpus(root)
        print(json.dumps({x["manifest"]["split"]: {"sha256": x["sha256"], "clips": len(x["manifest"]["entries"])}
                          for x in (dev, held)}))
        return 0
    if args.mode == "score":
        if not args.run_id:
            p.error("score requires a sealed run ID")
        return score(root, args.run_id)
    if not (args.authorize_live and args.confirm_jarvis_stopped and args.approved_model):
        p.error("run requires explicit live authorization, stopped Jarvis and the approved model fingerprint")
    if sys.platform != "win32" or Path(sys.executable) != ROOT / ".venv" / "Scripts" / "python.exe":
        p.error("live benchmark requires the Windows project interpreter")
    with exclusive_smoke():
        return run(root, args.approved_model)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (Blocked, ValueError, OSError, KeyError, TypeError, EOFError) as exc:
        # Exception detail can contain a private file path or transcript value.
        print(f"Checkpoint 2 stopped ({type(exc).__name__}). Check the local inputs and authorization.", file=sys.stderr)
        raise SystemExit(2) from None
