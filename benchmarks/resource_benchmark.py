"""Opt-in system/Jarvis resource benchmark; never starts Jarvis or local models.

Examples (run Jarvis separately for non-baseline scenarios):
  python -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60
  python -m benchmarks.resource_benchmark --scenario jarvis_idle --pid 1234 --duration 900

The caller should begin the named workload after the sampling window starts.
The harness does not automate voice, screen, vision, or computer actions.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core.telemetry import ResourceTelemetry, TelemetryRecorder

SCENARIOS = (
    "jarvis_stopped", "jarvis_idle", "wake_word_active", "voice_interaction",
    "screen_and_vision", "computer_automation", "combined_workload",
)
REQUIRES_JARVIS = set(SCENARIOS) - {"jarvis_stopped"}
_SAFE_LABEL = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,128}$")
_SECRET_LABEL = re.compile(r"api[_-]?key|token|secret|password|credential|bearer", re.IGNORECASE)


def run_benchmark(scenario: str, *, duration_s: float, interval_s: float,
                  jarvis_pid: int | None, output: str | Path,
                  workload_label: str | None = None) -> dict:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario: {scenario}")
    if duration_s <= 0 or interval_s < 0.25:
        raise ValueError("duration must be positive and interval must be at least 0.25 seconds")
    if scenario in REQUIRES_JARVIS and jarvis_pid is None:
        raise ValueError(f"--pid is required for scenario {scenario!r}; launch Jarvis separately")
    if scenario == "jarvis_stopped" and jarvis_pid is not None:
        raise ValueError("jarvis_stopped scenario cannot be assigned a Jarvis PID")

    run_id = str(uuid.uuid4())
    started_utc = datetime.now(timezone.utc).isoformat()
    if workload_label is not None and (not _SAFE_LABEL.fullmatch(workload_label)
                                       or _SECRET_LABEL.search(workload_label)):
        raise ValueError("workload_label must be an opaque identifier of at most 128 characters")
    try:
        git_revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                      text=True, timeout=2, check=True).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        git_revision = None
    try:
        git_worktree_dirty = bool(subprocess.run(["git", "status", "--porcelain"], capture_output=True,
                                                 text=True, timeout=2, check=True).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        git_worktree_dirty = None
    output_path = Path(output)
    recorder = TelemetryRecorder(output_path, run_id=run_id)
    telemetry = ResourceTelemetry(jarvis_pid=jarvis_pid)
    recorder.write({
        "record_type": "benchmark_run", "scenario": scenario,
        "started_at_utc": started_utc, "sampling_interval_seconds": interval_s,
        "requested_duration_seconds": duration_s, "jarvis_root_pid": jarvis_pid,
        "git_revision": git_revision, "git_worktree_dirty": git_worktree_dirty,
        "workload_label": workload_label,
        "conditions": "Normal user application workload retained; workload is manually exercised.",
    })
    print(f"Recording {scenario} for {duration_s:.1f}s at {interval_s:.2f}s intervals.")
    if scenario in REQUIRES_JARVIS:
        print("Exercise the named workload in the already running Jarvis instance during this window.")
    print(f"JSONL output: {output_path.resolve()}")

    start = time.monotonic()
    deadline = start + duration_s
    sample_count = 0
    status = "completed"
    try:
        while time.monotonic() < deadline:
            sample_started = time.monotonic()
            sample = telemetry.sample()
            sample.update({"run_id": run_id, "scenario": scenario, "sample_index": sample_count})
            recorder.write(sample)
            sample_count += 1
            remaining = min(interval_s - (time.monotonic() - sample_started), deadline - time.monotonic())
            if remaining > 0:
                time.sleep(remaining)
    except KeyboardInterrupt:
        status = "cancelled"
    finally:
        telemetry.close()
        ended_utc = datetime.now(timezone.utc).isoformat()
        recorder.write({"record_type": "benchmark_end", "scenario": scenario,
                        "ended_at_utc": ended_utc, "elapsed_seconds": time.monotonic() - start,
                        "sample_count": sample_count, "status": status})
        recorder.close()
    return {"run_id": run_id, "scenario": scenario, "sample_count": sample_count,
            "status": status, "output": str(output_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, required=True)
    parser.add_argument("--duration", type=float, default=60.0, help="recording duration in seconds")
    parser.add_argument("--interval", type=float, default=1.0, help="sample interval, minimum 0.25 seconds")
    parser.add_argument("--pid", type=int, help="Jarvis root process PID; required when Jarvis is running")
    parser.add_argument("--output", default="resource_measurements.jsonl", help="append-only JSONL output path")
    parser.add_argument("--workload-label", help="optional opaque, content-free run label")
    args = parser.parse_args()
    result = run_benchmark(args.scenario, duration_s=args.duration, interval_s=args.interval,
                           jarvis_pid=args.pid, output=args.output, workload_label=args.workload_label)
    print(f"Recorded {result['sample_count']} samples ({result['status']}).")
    return 0 if result["status"] == "completed" else 130


if __name__ == "__main__":
    raise SystemExit(main())

