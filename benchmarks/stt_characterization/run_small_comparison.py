"""Plan, download, or run one offline faster-whisper small diagnostic."""

import argparse
from functools import partial
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import wave

from benchmarks.stt_characterization import run_stt_confirmation as stt, small_profile as small
from benchmarks.stt_characterization.run_beam5_comparison import BASE, PINS as BASELINE_PINS, read_baseline
from core.isolated_worker import whisper_characterization as whisper
from core.resource_manager import WHISPER_SMALL_CHARACTERIZATION_MODEL


def snapshot_path():
    return whisper.cache_snapshot().parents[2] / small.CACHE_REPOSITORY / "snapshots" / small.REVISION


def candidate_requested(snapshot, *, benchmark, verify=True):
    if not benchmark:
        raise ValueError("Small diagnostics require the benchmark protocol.")
    overrides = small.worker_profile(whisper)
    if not verify:
        overrides["assets"] = lambda _snapshot: (small.PINS, None)
    with patch.multiple(whisper, **overrides):
        return whisper.requested(snapshot, benchmark=True)


class SmallAdmission:
    def __init__(self, manager):
        self._manager = manager
        self.characterization_sample = manager.characterization_sample
        self.request_characterization = partial(manager.request_characterization,
                                                model_id=WHISPER_SMALL_CHARACTERIZATION_MODEL)

    @property
    def active_lease_count(self):
        return self._manager.active_lease_count


def run_candidate_session(session, entries, root, evidence, contract, manager, emit, private):
    profile = SimpleNamespace(requested=candidate_requested, observed_fingerprint=whisper.observed_fingerprint)
    with patch.object(stt.runner, "whisper", profile):
        return stt.runner.run_session(session, entries, root, evidence, contract, SmallAdmission(manager), emit, private)


def download(snapshot):
    from huggingface_hub import snapshot_download

    path = snapshot_download(repo_id=small.REPOSITORY, revision=small.REVISION, allow_patterns=list(small.PINS),
                             cache_dir=str(snapshot.parents[2]), token=False, max_workers=1, etag_timeout=10)
    if Path(path).resolve() != snapshot.resolve():
        raise ValueError("Downloader returned an unexpected snapshot path.")
    return candidate_requested(snapshot, benchmark=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="inspect published pins and local cache without downloading")
    mode.add_argument("--authorize-download", action="store_true", help="download the pinned 486 MB snapshot only")
    mode.add_argument("--authorize-live", action="store_true", help="authorize one decode using the verified local cache")
    parser.add_argument("--confirm-jarvis-stopped", action="store_true")
    args = parser.parse_args(argv)
    if args.authorize_live and (not args.confirm_jarvis_stopped or sys.platform != "win32"
                                or Path(sys.executable) != stt.runner.ROOT / ".venv" / "Scripts" / "python.exe"):
        parser.error("live comparison requires stopped Jarvis and the Windows project interpreter")
    _, base, _, approved = stt.runner.model_contract()
    if approved != stt.APPROVED_MODEL:
        raise ValueError("Installed runtime differs from the beam-1 baseline configuration.")
    snapshot = snapshot_path()
    data, _ = candidate_requested(snapshot, benchmark=True, verify=False)
    expected = {**base, "repository": small.REPOSITORY, "revision": small.REVISION, "assets": small.PINS}
    if data != expected:
        raise ValueError("Candidate changes settings beyond the model identity and assets.")
    fingerprint = whisper.digest(data)
    if args.plan or args.authorize_download:
        print(json.dumps({"fingerprint": fingerprint, "configuration": data, "cache_path": str(snapshot),
                          "snapshot_exists": snapshot.is_dir(),
                          "payload_bytes": sum(pin["bytes"] for pin in small.PINS.values())}, indent=2), flush=True)
        if args.authorize_download:
            verified, _ = download(snapshot)
            if whisper.digest(verified) != fingerprint:
                raise ValueError("Downloaded assets do not match the candidate fingerprint.")
            print("Pinned small snapshot verified. Live inference requires separate authorization.")
        return 0
    if not snapshot.is_dir():
        raise stt.runner.Blocked("Pinned small snapshot is missing. Authorize the separate download first.")
    root = stt.corpus.local_root(Path(os.environ["USERPROFILE"]) / "AppData" / "Local" / BASE)
    raw, entry, recording, baseline, job = read_baseline(root)
    directory = root / ("stt-small-" + uuid4().hex[:12])
    with stt.runner.exclusive_smoke():
        verified, identities = candidate_requested(snapshot, benchmark=True)
        profile = {"requested_model": fingerprint, "model_id": WHISPER_SMALL_CHARACTERIZATION_MODEL,
                   "configuration": data, "worker_entry_sha256": stt.runner.file_hash(Path(small.__file__)),
                   "base_result_sha256": BASELINE_PINS["realtek/result.json"], "pcm_sha256": entry["pcm_sha256"]}
        result = stt.run_take(directory, raw, entry, {**recording, "small_diagnostic": profile},
                              (snapshot, verified, identities, whisper.digest(verified)), show_hypothesis=True,
                              expected_model=fingerprint, session_runner=run_candidate_session)
    comparable = (result["status"] == "COMPLETE" and result["cleanup_verified"] and result["lease_released"]
                  and result["observed_model"] == whisper.observed_fingerprint(fingerprint, job["effective"], benchmark=True))
    comparison = {"profile": profile, "base_beam1": baseline, "small_beam1": result, "comparable": comparable}
    stt.runner.json_file(directory / "comparison.json", comparison)
    print(json.dumps(comparison, indent=2))
    print(f"Private comparison evidence: {directory}")
    return 0 if comparable else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, wave.Error, stt.runner.Blocked, whisper.CharacterizationError) as exc:
        print(f"Small comparison stopped: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
