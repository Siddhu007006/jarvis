"""Standalone checkpoint 2 runner with private hypotheses and content-free evidence."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import mmap
import os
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
        stream.flush()
        os.fsync(stream.fileno())


def append(stream, row):
    stream.write(metrics.canonical(row) + b"\n")
    stream.flush()


def schedule(development, heldout, profile="full"):
    config = metrics.PROFILES[profile]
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


def pilot_schedule(development):
    sessions = []
    for noise in corpus.CONDITIONS:
        clips = [entry["clip_id"] for entry in development if entry["condition"] == noise]
        if len(clips) < 3 or len(set(clips)) != len(clips):
            raise ValueError("pilot requires three distinct development recordings per noise condition")
        for temperature, indices in (("process-cold", (0,)), ("warm", (0, 1, 2))):
            condition = f"{noise}/{temperature}"
            session_id = f"pilot-{noise}-{temperature}"
            attempts = []
            for index in indices:
                warmup = temperature == "warm" and index == 0
                attempts.append({"attempt_id": f"{session_id}-{index}", "clip_id": clips[index],
                                 "condition": condition, "warmup": warmup, "wer_primary": not warmup})
            sessions.append({"session_id": session_id, "attempts": attempts})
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
              "requested": requested, "cache_status": "FILESYSTEM_CACHE_UNVERIFIED",
              "runner_sha256": file_hash(Path(__file__))}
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
            started = time.monotonic_ns()
            entry = entries[attempt["clip_id"]]
            pcm = corpus.read_clip(root / entry["split"], entry)
            if lease.work_deadline - time.monotonic() < STAGE_AND_DECODE_S:
                del pcm
                report["remaining_reason"] = "LEASE_WINDOW_TOO_SHORT"
                break
            active = attempt, started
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
        if str(exc) == "RUNTIME_UNSUPPORTED":
            report["configuration_verified"] = False
        stopped = True
        if active is not None:
            emit(public_attempt(active[0], status, active[1]))
        elif status != "CANCELLED" and (status == "ADMISSION_DENIED" or phase in ("startup", "load")):
            # One real admission/setup attempt is associated with the next measured slot.
            # Other slots in the warm group have not been attempted.
            attempt = next(a for a in session["attempts"][emitted:] if not a["warmup"])
            emit(public_attempt(attempt, status))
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


def sources_match_plan(target, plan, current):
    if plan["sources"] == current:
        return True
    # This frozen pilot predates the resume fix. Keep its plan and evidence
    # hashes intact, and allow only the runner hash to differ for that plan.
    runner = "benchmarks/stt_characterization/run_checkpoint2.py"
    return (target.name == "20261202T141325Z-checkpoint2-pilot-350bdb7f"
            and plan.get("pilot") is True and runner in current
            and file_hash(target / "plan.json") == "628d9fc3dba22f69b80cd4a493ee83192c506f6531bfd9cf868924c084ca7953"
            and plan["sources"] == {**current, runner: "a611421dbfe2546a43fd81b3aa925dc9619c534209958ce6ecee6f136e63e05d"})


def run_path(run_id):
    if re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-checkpoint2(?:-fast-track|-pilot)?-[0-9a-f]{8}", run_id or "") is None:
        raise ValueError("invalid run ID")
    target = EVIDENCE / run_id
    if not target.is_dir() or target.resolve() != target:
        raise ValueError("run evidence is missing or redirected")
    return target


def next_part(plan, recorded, ordinal):
    for group in plan["sessions"]:
        measured = [a for a in group["attempts"] if not a["warmup"] and a["attempt_id"] not in recorded]
        if not measured:
            continue
        session_id = f"part-{ordinal:05}"
        warmup = [a for a in group["attempts"] if a["warmup"]]
        if warmup and warmup[0]["attempt_id"] in recorded:
            warmup = [{**warmup[0], "attempt_id": session_id + "-warmup"}]
        return {"session_id": session_id, "group_id": group["session_id"], "attempts": warmup + measured}
    return None


def part_files(part, private_dir):
    return (part / (part.name + "-job.json"), part / (part.name + "-samples.jsonl"),
            part / "attempts.jsonl", private_dir / "parts" / part.name / "hypotheses.jsonl")


def part_hashes(files):
    if any(path.is_symlink() or (path.exists() and path.resolve() != path) for path in files):
        raise Blocked("BOUNDARY_INVALID")
    return {path.name: file_hash(path) if path.is_file() else None for path in files}


def progress(target, private_dir, plan):
    """Read complete parts in verified schedule order."""
    recorded, jobs, private_files = {}, [], []
    plan_sha = previous = file_hash(target / "plan.json")
    safe = True
    parts_dir = target / "parts"
    if parts_dir.resolve() != parts_dir or not parts_dir.is_dir():
        raise Blocked("BOUNDARY_INVALID")
    for ordinal, part in enumerate(sorted(parts_dir.iterdir()), 1):
        session = next_part(plan, recorded, ordinal)
        if not safe or session is None or part.name != session["session_id"] or part.resolve() != part:
            raise Blocked("BOUNDARY_INVALID")
        claim = {"session": session, "plan_sha256": plan_sha, "previous_sha256": previous}
        claim_file, commit_file = part / "claim.json", part / "commit.json"
        if not commit_file.is_file():
            raise Blocked("UNVERIFIED_SESSION_BOUNDARY")
        commit = corpus.read_json(commit_file)
        if corpus.read_json(claim_file) != claim or commit["claim_sha256"] != file_hash(claim_file):
            raise Blocked("BOUNDARY_INVALID")
        files = part_files(part, private_dir)
        job_file, samples_file, attempts_file, private_file = files
        actual = part_hashes(files)
        if (actual != commit["files"] or any(actual[path.name] is None for path in
                                             (job_file, attempts_file, private_file))):
            raise Blocked("BOUNDARY_INVALID")
        job = corpus.read_json(job_file)
        if job["session_id"] != part.name or job["condition"] != session["attempts"][0]["condition"]:
            raise Blocked("BOUNDARY_INVALID")
        offered = {row["attempt_id"]: row for row in session["attempts"]}
        ordered = list(offered)
        last = -1
        for row in json_lines(attempts_file, limit=65536):
            trial = row["attempt_id"]
            if (trial in recorded or trial not in offered or row["session_id"] != part.name
                    or row["status"] not in metrics.ATTEMPT_STATUSES or row["status"] == "NOT_RUN"
                    or any(row.get(key) != value for key, value in offered[trial].items())
                    or ordered.index(trial) <= last):
                raise Blocked("BOUNDARY_INVALID")
            recorded[trial] = row
            last = ordered.index(trial)
        jobs.append({**job, "samples_verified": actual[samples_file.name] is not None})
        private_files.append(private_file)
        previous = file_hash(commit_file)
        safe = boundary_safe(job)
    return recorded, jobs, private_files, previous, safe


def boundary_safe(job):
    return (job["cleanup_verified"] and job.get("lease_released", True)
            and job.get("lease_within_deadline", True) and job.get("assets_verified", True)
            and job.get("configuration_verified", True))


def verified_resume_plan(root, run_id, profile):
    target = run_path(run_id)
    plan = corpus.read_json(target / "plan.json")
    pilot = plan.get("pilot", False)
    label = run_id.split("-", 1)[1].rsplit("-", 1)[0]
    expected = "checkpoint2-pilot" if pilot else "checkpoint2-fast-track" if profile == "fast-track" else "checkpoint2"
    if (plan["run_id"] != run_id or type(pilot) is not bool or label != expected
            or (pilot and profile != "fast-track") or len(plan["corpus_manifests"]) != (1 if pilot else 2)
            or plan["contract"] != metrics.contract_digest(profile) or plan["method"] != metrics.PROFILES[profile]
            or not sources_match_plan(target, plan, source_hashes())):
        raise Blocked("FROZEN_PLAN_MISMATCH")
    if (target / "run-seal.json").exists():
        raise Blocked("RUN_ALREADY_SEALED")
    private_dir = corpus.local_root(root / "runs" / run_id)
    if not progress(target, private_dir, plan)[-1]:
        raise Blocked("UNVERIFIED_SESSION_BOUNDARY")
    return plan


def evidence_valid(job):
    return (boundary_safe(job) and job["samples_verified"] and not job.get("telemetry_error") and job["telemetry_samples"] > 0
            and not job.get("resource_evidence_incomplete"))


def execute_part(target, private_dir, session, previous, plan_sha, entries, root, contract, manager):
    session_id = session["session_id"]
    part = target / "parts" / session_id
    private_part = private_dir / "parts" / session_id
    part.mkdir()
    claim_file = part / "claim.json"
    json_file(claim_file, {"session": session, "plan_sha256": plan_sha, "previous_sha256": previous})
    private_part.mkdir()
    files = part_files(part, private_dir)
    _, samples_file, attempts_file, private_file = files
    rows = []
    with attempts_file.open("xb") as public, private_file.open("xb") as private:
        def emit(row):
            record = {**row, "session_id": session_id}
            append(public, record)
            rows.append(record)
        pause, job = run_session(session, entries, root, part, contract, manager, emit, private)
        for stream in (public, private):
            stream.flush()
            os.fsync(stream.fileno())
    commit_file = part / "commit.json"
    hashes = part_hashes(files)
    corpus.atomic_json(commit_file, {"claim_sha256": file_hash(claim_file), "files": hashes})
    return rows, {**job, "samples_verified": hashes[samples_file.name] is not None}, file_hash(commit_file), pause


def summaries(recorded, jobs, profile="full", *, pilot=False):
    stats = {}
    config = metrics.PROFILES[profile]
    for condition in config["conditions"]:
        rows = [row for row in recorded.values() if row["condition"] == condition and not row["warmup"]]
        planned = config["trials_per_condition"]
        if pilot:
            planned = config["pilot"]["warm_per_condition" if condition.endswith("/warm") else "cold_per_condition"]
        summary = metrics.latency_summary(rows, planned, bootstrap=not pilot)
        relevant = [job for job in jobs if job["condition"] == condition]
        loaded = [job for job in relevant if "observed" in job]
        visible = [job for job in loaded if job.get("sampled_live", 0) > 0]
        sample_fields = ("private_bytes", "working_set_bytes")
        covered = {key: sum(job.get("sampled_visible_tree_peak", {}).get(key) is not None for job in visible)
                   for key in sample_fields}
        summary["resource_coverage"] = {"loaded_jobs": len(loaded), "live_sampled_jobs": len(visible),
                                        "sampled_peak_jobs": covered}
        if any(not evidence_valid(job) for job in relevant) or (loaded and not all(covered.values())):
            summary["verdict"] = "INCONCLUSIVE"
        if pilot:
            for key in ("verdict", "timely_wilson_95", "timely_cluster_95", "wilson_note", "p50_soft_met"):
                del summary[key]
            summary["evidence_complete"] = bool(loaded) and all(covered.values()) and all(evidence_valid(job) for job in relevant)
        loads = [job["load_ns"] for job in relevant if "load_ns" in job]
        summary["model_initialization"] = {"count": len(loads), "p50_ns": metrics.percentile(loads, .5),
            "p95_ns": metrics.percentile(loads, .95), "p99_ns": metrics.percentile(loads, .99),
            "max_ns": max(loads, default=None)}
        stats[condition] = summary
    return stats


def run(root, approved_model, *, run_id=None, max_sessions=None, profile="full", pilot=False):
    if pilot and profile != "fast-track":
        raise ValueError("a pilot requires the fast-track profile")
    saved_plan = verified_resume_plan(root, run_id, profile) if run_id is not None else None
    if saved_plan is not None and pilot != saved_plan.get("pilot", False):
        raise Blocked("FROZEN_PLAN_MISMATCH")
    contract = model_contract()
    if approved_model != contract[3]:
        raise Blocked("APPROVED_MODEL_FINGERPRINT_REQUIRED")
    if not EVIDENCE.is_dir() or EVIDENCE.resolve() != EVIDENCE:
        raise Blocked("EVIDENCE_DIRECTORY_UNAVAILABLE")
    if pilot:
        documents = [corpus.sealed(root, "development", profile)[0]]
        sessions = pilot_schedule(documents[0]["manifest"]["entries"])
    else:
        documents = corpus.load_corpus(root, profile)
        sessions = schedule(*(doc["manifest"]["entries"] for doc in documents), profile=profile)
    entries = {e["clip_id"]: {key: value for key, value in e.items() if key not in ("reference", "microphone")} |
               {"split": split} for split, doc in zip(corpus.SPLITS, documents) for e in doc["manifest"]["entries"]}
    corpus_ids = [doc["sha256"] for doc in documents]
    del documents
    sources = source_hashes()
    platform = {"windows_build": sys.getwindowsversion().build, "python": sys.version}
    resume = run_id is not None
    if resume:
        target = run_path(run_id)
    else:
        label = "checkpoint2-pilot" if pilot else "checkpoint2-fast-track" if profile == "fast-track" else "checkpoint2"
        run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{label}-{uuid4().hex[:8]}"
        target = EVIDENCE / run_id
    private_dir = corpus.local_root(root / "runs" / run_id)
    plan = {"run_id": run_id, "contract": metrics.contract_digest(profile), "method": metrics.PROFILES[profile],
            "corpus_manifests": corpus_ids, "configuration": contract[1], "requested": contract[3],
            "sessions": sessions, "sources": sources, "platform": platform}
    if pilot:
        plan["pilot"] = True
    if resume:
        plan["sources"] = saved_plan["sources"]
        if saved_plan != plan or corpus.read_json(target / "plan.json") != saved_plan:
            raise Blocked("FROZEN_PLAN_MISMATCH")
    else:
        (private_dir / "parts").mkdir(parents=True)
        (target / "parts").mkdir(parents=True)
        json_file(target / "plan.json", plan)
    print(f"Evidence {target}. Run ID {run_id}", flush=True)
    plan_sha = file_hash(target / "plan.json")
    recorded, jobs, _, previous, safe = progress(target, private_dir, plan)
    if not safe:
        raise Blocked("UNVERIFIED_SESSION_BOUNDARY")
    manager = get_resource_manager()
    initial_jobs = len(jobs)
    while session := next_part(plan, recorded, len(jobs) + 1):
        if max_sessions is not None and len(jobs) - initial_jobs >= max_sessions:
            print("Paused at the requested session limit.")
            return 2
        if source_hashes() != sources:
            raise Blocked("SOURCE_CHANGED")
        rows, job, previous, pause = execute_part(
            target, private_dir, session, previous, plan_sha, entries, root, contract, manager)
        recorded.update((row["attempt_id"], row) for row in rows)
        jobs.append(job)
        pending = next_part(plan, recorded, len(jobs) + 1) is not None
        if not boundary_safe(job) or (pilot and (pause or "remaining_reason" in job)) or (
                pending and (pause or not any(not row["warmup"] for row in rows))):
            print("Paused at the recorded boundary. Use status before a separately authorized resume.")
            return 2
    if source_hashes() != sources:
        raise Blocked("SOURCE_CHANGED")
    corpus.atomic_json(target / "run-seal.json", {"run_id": run_id, "plan_sha256": plan_sha,
                       "final_part_sha256": previous, "latency": summaries(recorded, jobs, profile, pilot=pilot)})
    print(f"All scheduled slots have outcomes for {run_id}. Score the sealed run separately.")
    return 0


def status(root, run_id, profile="full"):
    target = run_path(run_id)
    plan = corpus.read_json(target / "plan.json")
    metrics.require_contract(plan["contract"], profile)
    private_dir = corpus.local_root(root / "runs" / run_id)
    try:
        recorded, _, _, _, safe = progress(target, private_dir, plan)
    except Blocked as exc:
        print(json.dumps({"run_id": run_id, "verified_resume_boundary": False, "reason": str(exc),
                          "verdict": "INCONCLUSIVE"}, indent=2))
        return 2
    pending = sum(not a["warmup"] and a["attempt_id"] not in recorded
                  for group in plan["sessions"] for a in group["attempts"])
    sealed = (target / "run-seal.json").is_file()
    print(json.dumps({"run_id": run_id, "pending_measured": pending,
                      "recorded_measured": sum(not row["warmup"] for row in recorded.values()),
                      "verified_resume_boundary": safe, "sealed": sealed,
                      "verdict": "INCONCLUSIVE" if pending or not safe or not sealed else "AWAITING_SCORE"}, indent=2))
    return 0


def json_lines(path, *, limit):
    data = corpus.bounded_file(path, limit)
    return [json.loads(line) for line in data.splitlines()]


def score(root, run_id, profile="full"):
    target = run_path(run_id)
    private_dir = corpus.local_root(root / "runs" / run_id)
    plan_file = target / "plan.json"
    plan = corpus.read_json(plan_file)
    pilot = plan.get("pilot", False)
    metrics.require_contract(plan["contract"], profile)
    if not (target / "run-seal.json").is_file():
        raise Blocked("INCOMPLETE_RUN_INCONCLUSIVE")
    sealed_run = corpus.read_json(target / "run-seal.json")
    recorded, jobs, private_files, previous, safe = progress(target, private_dir, plan)
    if (not sources_match_plan(target, plan, source_hashes())
            or file_hash(plan_file) != sealed_run["plan_sha256"]
            or not safe or next_part(plan, recorded, len(jobs) + 1) is not None
            or previous != sealed_run["final_part_sha256"] or summaries(recorded, jobs, profile, pilot=pilot) != sealed_run["latency"]):
        raise ValueError("run evidence seal differs")
    documents = [corpus.sealed(root, "development", profile)[0]] if pilot else corpus.load_corpus(root, profile)
    if plan["corpus_manifests"] != [doc["sha256"] for doc in documents]:
        raise ValueError("corpus manifest differs from the sealed run")
    planned_refs = {attempt["clip_id"] for session in plan["sessions"] for attempt in session["attempts"]
                    if attempt["wer_primary"]}
    refs = {entry["clip_id"]: entry for entry in documents[-1]["manifest"]["entries"]
            if not pilot or entry["clip_id"] in planned_refs}
    primary = {row["attempt_id"]: row for row in recorded.values() if row["wer_primary"] and row["status"] == "OK"}
    errors, seen = [], set()
    for row in (row for path in private_files for row in json_lines(path, limit=65536)):
        clip_id = row["clip_id"]
        ref = refs[clip_id]
        if (row["attempt_id"] not in primary or primary[row["attempt_id"]]["clip_id"] != clip_id
                or row["input_sha256"] != ref["pcm_sha256"] or clip_id in seen):
            raise ValueError("private hypothesis does not match the predetermined accuracy attempt")
        seen.add(clip_id)
        errors.append({"clip_id": clip_id, "stratum": tuple(ref[k] for k in ("condition", "category", "length")),
                        "errors": metrics.word_errors(ref["reference"], row["text"])})
    scorecard = metrics.accuracy_summary(errors, len(refs), bootstrap=not pilot)
    if pilot:
        for key in ("verdict", "cluster_95"):
            del scorecard[key]
        json_file(target / "score.json", {"scope": "development-pilot", "accuracy": scorecard,
                                           "latency": sealed_run["latency"]})
        print(f"Development pilot observations saved to {target / 'score.json'}")
        return 0
    breakdown = {}
    for index, key in enumerate(("condition", "category", "length")):
        breakdown[key] = {label: metrics.accuracy_summary([row for row in errors if row["stratum"][index] == label],
            sum(ref[key] == label for ref in refs.values()), bootstrap=False) for label in sorted({r[key] for r in refs.values()})}
    verdicts = [scorecard["verdict"], *(row["verdict"] for row in sealed_run["latency"].values())]
    verdict = "INCONCLUSIVE" if "INCONCLUSIVE" in verdicts else (
        "TARGET_NOT_MET" if "TARGET_NOT_MET" in verdicts else "TARGET_MET")
    output = {"verdict": verdict, "accuracy": scorecard, "breakdown": breakdown, "latency": sealed_run["latency"]}
    if profile == "fast-track":
        output.update(scope="preliminary", production_qualification=False)
    json_file(target / "score.json", output)
    label = "Preliminary " if profile == "fast-track" else ""
    print(f"{label}{verdict}. Scorecard written to {target / 'score.json'}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("plan", "model-identity", "validate", "pilot", "run", "resume", "status", "score"))
    p.add_argument("--root")
    p.add_argument("--profile", choices=metrics.PROFILES, default="full")
    p.add_argument("--contract")
    p.add_argument("--approved-model")
    p.add_argument("--run-id")
    p.add_argument("--max-sessions", type=int)
    p.add_argument("--confirm-private-local", action="store_true")
    p.add_argument("--authorize-live", action="store_true")
    p.add_argument("--authorize-pilot", action="store_true")
    p.add_argument("--confirm-pilot-reviewed", action="store_true")
    p.add_argument("--confirm-jarvis-stopped", action="store_true")
    args = p.parse_args(argv)
    if args.mode == "plan":
        print(json.dumps({"sha256": metrics.contract_digest(args.profile), "contract": metrics.PROFILES[args.profile]}, indent=2))
        return 0
    if args.mode == "model-identity":
        _, config, _, digest = model_contract()
        print(json.dumps({"sha256": digest, "configuration": config}, indent=2))
        return 0
    if not args.root or not args.confirm_private_local:
        p.error("supply the private local corpus root and explicit confirmation")
    metrics.require_contract(args.contract, args.profile)
    root = corpus.local_root(args.root)
    if args.mode == "validate":
        dev, held = corpus.load_corpus(root, args.profile)
        print(json.dumps({x["manifest"]["split"]: {"sha256": x["sha256"], "clips": len(x["manifest"]["entries"])}
                          for x in (dev, held)}))
        return 0
    if args.mode in ("status", "score"):
        if not args.run_id:
            p.error("supply the run ID")
        return status(root, args.run_id, args.profile) if args.mode == "status" else score(root, args.run_id, args.profile)
    if (args.mode == "resume") != bool(args.run_id):
        p.error("resume requires a run ID and run starts a new schedule")
    if args.max_sessions is not None and args.max_sessions < 1:
        p.error("session limit must be positive")
    pilot = args.mode == "pilot"
    if args.mode == "resume":
        pilot = verified_resume_plan(root, args.run_id, args.profile).get("pilot", False)
    if pilot and (args.profile != "fast-track" or not args.authorize_pilot or args.authorize_live):
        p.error("pilot requires fast-track and its separate --authorize-pilot")
    if not pilot and (not args.authorize_live or args.authorize_pilot or
                      (args.profile == "fast-track" and not args.confirm_pilot_reviewed)):
        p.error("benchmark requires separate live authorization and fast-track requires pilot review")
    if not (args.confirm_jarvis_stopped and args.approved_model):
        p.error("execution requires stopped Jarvis and the approved model fingerprint")
    if sys.platform != "win32" or Path(sys.executable) != ROOT / ".venv" / "Scripts" / "python.exe":
        p.error("live benchmark requires the Windows project interpreter")
    with exclusive_smoke():
        return run(root, args.approved_model, run_id=args.run_id, max_sessions=args.max_sessions,
                   profile=args.profile, pilot=pilot)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Blocked as exc:
        print(f"Checkpoint 2 blocked: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        print("Checkpoint 2 interrupted. Check status before resuming.", file=sys.stderr)
        raise SystemExit(130) from None
    except (ValueError, OSError, KeyError, TypeError, EOFError) as exc:
        # Exception detail can contain a private file path or transcript value.
        print(f"Checkpoint 2 stopped ({type(exc).__name__}). Check the local inputs and authorization.", file=sys.stderr)
        raise SystemExit(2) from None
