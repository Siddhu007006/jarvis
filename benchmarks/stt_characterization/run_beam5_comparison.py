"""One offline beam-5 decode of the saved Realtek take."""

import argparse
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import wave

from benchmarks.stt_characterization import run_stt_confirmation as stt
from benchmarks.stt_characterization.beam5_worker import beam5_decode
from core.isolated_worker import lifecycle, whisper_characterization as whisper


BASE = stt.TAKE.parent / "stt-comparison-2c62fce75545"
PINS = {
    "realtek-original.wav": "82b28591095644e6f414f8825b4d36a68d05ee860d5bc52a4bb41cff9f9ce1d0",
    "realtek/input.json": "f5623d46877de2efd081e68a4ba8ba4af630378d3077362f0a98b38d54595c69",
    "realtek/result.json": "d6625c5e453959f883a0e89bc5cd2eb40f6a88856ca1625fd2b4d5e799b5a47a",
    "realtek/realtek-job.json": "2eeefaf0e65beecb32a43cd95dabbc4068186573e5472cc37034049a4d56b09f",
}


class Beam5Worker(lifecycle.IsolatedWorker):
    def __init__(self, *, characterization, benchmark):
        if not benchmark:
            raise ValueError("Beam-5 diagnostics require a benchmark characterization lease.")
        super().__init__(characterization=characterization, benchmark=True)
        self.argv = (*self.argv[:3], str(Path(__file__).with_name("beam5_worker.py")), *self.argv[4:])


def candidate_requested(snapshot, *, benchmark):
    if not benchmark:
        raise ValueError("Beam-5 diagnostics require the benchmark protocol.")
    requested, identities = whisper.requested(snapshot, benchmark=True)
    if whisper.digest(requested) != stt.APPROVED_MODEL:
        raise ValueError("Model assets or beam-1 configuration differ from the approved configuration.")
    return {**requested, "decode": beam5_decode(requested["decode"])}, identities


def run_candidate_session(*args):
    # Limit the overrides to the standalone runner's references. The core
    # worker launcher, protocol, scoring and ResourceManager stay untouched.
    profile = SimpleNamespace(requested=candidate_requested, observed_fingerprint=whisper.observed_fingerprint)
    with patch.object(stt.runner, "lifecycle", SimpleNamespace(IsolatedWorker=Beam5Worker)), \
            patch.object(stt.runner, "whisper", profile):
        return stt.runner.run_session(*args)


def read_baseline(root):
    documents = {}
    for name, expected in PINS.items():
        cap = stt.corpus.MAX_WAV_BYTES if name.endswith(".wav") else stt.corpus.MAX_MANIFEST_BYTES
        data = stt.corpus.bounded_file(root / name, cap)
        if stt.corpus.sha(data) != expected:
            raise ValueError(f"Reviewed Realtek baseline changed: {name}")
        documents[name] = data if name.endswith(".wav") else json.loads(data)
    raw = documents["realtek-original.wav"]
    saved = documents["realtek/input.json"]
    result = documents["realtek/result.json"]
    job = documents["realtek/realtek-job.json"]
    _, entry, recording = stt.inspect_audio(raw, "realtek-original.wav", saved["recording"]["device"])
    attempt, = result["attempts"]
    if (entry["pcm_sha256"] != saved["recording"]["pcm_sha256"] or entry["clip_id"] != attempt["clip_id"]
            or saved["requested_model"] != stt.APPROVED_MODEL or job["requested"] != stt.APPROVED_MODEL
            or job["runner_sha256"] != stt.runner.file_hash(Path(stt.runner.__file__))
            or result["status"] != "COMPLETE" or not stt.runner.boundary_safe(job)
            or result["observed_model"] != whisper.observed_fingerprint(stt.APPROVED_MODEL, job["effective"], benchmark=True)):
        raise ValueError("Saved beam-1 evidence does not match the reviewed input and configuration.")
    return raw, entry, recording, result, job


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--authorize-live", action="store_true")
    parser.add_argument("--confirm-jarvis-stopped", action="store_true")
    args = parser.parse_args(argv)
    if args.authorize_live and (not args.confirm_jarvis_stopped or sys.platform != "win32"
                                or Path(sys.executable) != stt.runner.ROOT / ".venv" / "Scripts" / "python.exe"):
        parser.error("live comparison requires stopped Jarvis and the Windows project interpreter")
    root = stt.corpus.local_root(Path(os.environ["USERPROFILE"]) / "AppData" / "Local" / BASE)
    raw, entry, recording, baseline, job = read_baseline(root)
    snapshot = whisper.cache_snapshot()
    data, identities = candidate_requested(snapshot, benchmark=True)
    fingerprint = whisper.digest(data)
    profile = {"pcm_sha256": entry["pcm_sha256"], "requested_model": fingerprint, "decode": data["decode"],
               "worker_entry_sha256": stt.runner.file_hash(Path(__file__).with_name("beam5_worker.py")),
               "baseline": {"requested_model": stt.APPROVED_MODEL, "decode": whisper.DECODE_ARGS,
                            "result_sha256": PINS["realtek/result.json"]}}
    if args.inspect:
        print(json.dumps(profile, indent=2))
        return 0
    directory = root / ("stt-beam5-" + uuid4().hex[:12])
    with stt.runner.exclusive_smoke():
        result = stt.run_take(directory, raw, entry, {**recording, "beam5_diagnostic": profile},
                              (snapshot, data, identities, fingerprint), show_hypothesis=True,
                              expected_model=fingerprint, session_runner=run_candidate_session)
    comparable = (result["status"] == "COMPLETE" and result["cleanup_verified"] and result["lease_released"]
                  and result["observed_model"] == whisper.observed_fingerprint(fingerprint, job["effective"], benchmark=True))
    comparison = {"profile": profile, "beam1": baseline, "beam5": result, "comparable": comparable}
    stt.runner.json_file(directory / "comparison.json", comparison)
    print(json.dumps(comparison, indent=2))
    print(f"Private comparison evidence: {directory}")
    return 0 if comparable else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, wave.Error, stt.runner.Blocked, whisper.CharacterizationError) as exc:
        print(f"Beam-5 comparison stopped: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
