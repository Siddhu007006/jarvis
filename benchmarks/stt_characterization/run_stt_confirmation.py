"""Run one explicitly authorized, offline decode of the owner-confirmed pTron take."""

import argparse
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
import wave

from benchmarks.stt_characterization import checkpoint2_corpus as corpus, checkpoint2_metrics as metrics
from benchmarks.stt_characterization import run_checkpoint2 as runner


TAKE = Path("JarvisMK37/MicrophoneComparison/ba6876eda6d34a9a81d2db0c7e18a849/realtek.wav")
WAV_SHA256 = "b5bf8b2fd9766e6e72631cc2bce1f176980588aef2f2112890bdaab87905e31a"
PCM_SHA256 = "c2844db0ad1fdd4f4ae2a5bdc74acdc808533d6d79cbab247542b40979cb2281"
APPROVED_MODEL = "4a5756543b3a65179f7f195cde588da4d9ff5d285782ecf1c4e92922d35e032d"
REFERENCE = "Show the pytest failure and its traceback."
PILOT_BASELINE = {"run_id": "20261202T141325Z-checkpoint2-pilot-350bdb7f",
                  "attempt_id": "pilot-noise-process-cold-0", "wer": 1.0}


def inspect_take(path):
    raw = corpus.bounded_file(path, corpus.MAX_WAV_BYTES)
    if corpus.sha(raw) != WAV_SHA256:
        raise ValueError("Confirmation WAV digest differs from the reviewed recording.")
    pcm, entry, recording = inspect_audio(raw, path.name, {
        "name": "pTron Bluetooth", "selection_index": 2, "host_api": None,
        "provenance": "owner-confirmed; capture did not persist device metadata",
    })
    if corpus.sha(pcm) != PCM_SHA256:
        raise ValueError("Confirmation PCM differs from the reviewed recording.")
    return raw, entry, recording


def inspect_audio(raw, filename, device):
    with wave.open(io.BytesIO(raw), "rb") as reader:
        if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getcomptype()) != (
                1, 2, corpus.wire.PCM_RATE, "NONE"):
            raise ValueError("Confirmation requires mono 16 kHz PCM16.")
        frames = reader.getnframes()
        pcm = reader.readframes(frames)
    if corpus.pcm_check(pcm) != frames or corpus.wav_bytes(pcm) != raw:
        raise ValueError("Confirmation PCM is incomplete or has an unexpected WAV layout.")
    speech = corpus.estimate_speech_boundaries(pcm)
    if speech is None:
        raise ValueError("No sustained speech detected in the reviewed recording.")
    corpus.check_boundaries(frames, speech, "short")
    digest = corpus.sha(pcm)
    entry = {"clip_id": digest[:32], "split": "development", "length": "short", "frames": frames,
             "speech_frames": speech, "pcm_sha256": digest, "wav_sha256": corpus.sha(raw)}
    recording = {**entry, "source_filename": filename, "rate_hz": corpus.wire.PCM_RATE, "channels": 1,
                 "duration_s": frames / corpus.wire.PCM_RATE,
                 "detected_speech_s": [n / corpus.wire.PCM_RATE for n in speech],
                 "device": device}
    return pcm, entry, recording


def confirm(path, raw, entry, recording, contract):
    evidence = path.parent / ("stt-confirmation-" + uuid4().hex[:12])
    summary = run_take(evidence, raw, entry, recording, contract)
    print(json.dumps(summary, indent=2))
    print(f"Evidence saved to {evidence}")
    return {"COMPLETE": 0, "BLOCKED": 2, "INCOMPLETE": 1}[summary["status"]]


def run_take(evidence, raw, entry, recording, contract, *, show_hypothesis=False,
             expected_model=APPROVED_MODEL, session_runner=None):
    if contract[3] != expected_model:
        raise ValueError("Current model or decoding identity differs from the approved pilot fingerprint.")
    session_id = evidence.name
    evidence.mkdir()
    clip = entry["clip_id"]
    attempt = {"attempt_id": session_id, "clip_id": clip, "condition": "development-confirmation/process-cold",
               "warmup": False, "wer_primary": True}
    session = {"session_id": session_id, "attempts": [attempt]}
    runner.json_file(evidence / "input.json", {"recording": recording, "attempt": attempt,
                                              "requested_model": expected_model, "pilot_baseline": PILOT_BASELINE})
    attempts = []
    with io.BytesIO() as private, TemporaryDirectory(prefix="input-", dir=evidence) as temporary:
        # Supply the unchanged WAV to the existing hash-checking corpus reader.
        # Stage it only for this session and keep the hypothesis in memory.
        root = Path(temporary)
        development = root / "development"
        development.mkdir()
        (development / f"{clip}.wav").write_bytes(raw)
        run_session = session_runner or runner.run_session
        paused, job = run_session(session, {clip: entry}, root, evidence, contract,
                                  runner.get_resource_manager(), attempts.append, private)
        summary = {"attempts": attempts, "status": "INCOMPLETE", "job": f"{session_id}-job.json"}
        if len(attempts) == 1 and attempts[0]["status"] == "OK":
            payload = private.getvalue().splitlines()
            if len(payload) != 1:
                raise ValueError("Confirmation must return exactly one private hypothesis.")
            hypothesis = json.loads(payload[0])
            if (hypothesis["attempt_id"], hypothesis["clip_id"], hypothesis["input_sha256"]) != (
                    session_id, clip, entry["pcm_sha256"]):
                raise ValueError("Confirmation result does not match the reviewed audio.")
            s, d, i, words = metrics.word_errors(REFERENCE, hypothesis["text"])
            if show_hypothesis:
                print(f"{session_id} local review\nReference  {REFERENCE}\nRecognized {hypothesis['text']}")
            summary["recognition"] = {"substitutions": s, "deletions": d, "insertions": i, "reference_words": words,
                                      "wer": (s + d + i) / words, "exact_match": (s + d + i) == 0,
                                      "pilot_wer": PILOT_BASELINE["wer"]}
            if not paused and runner.boundary_safe(job) and job["worker"]["job_empty_verified"]:
                summary["status"] = "COMPLETE"
            else:
                summary["reason"] = "EVIDENCE_OR_CLEANUP_INCOMPLETE"
        elif job.get("failure") == "ADMISSION_DENIED":
            summary.update(status="BLOCKED", reason=job["admission"])
        else:
            summary["reason"] = job.get("failure") or job.get("remaining_reason") or "EVIDENCE_INCOMPLETE"

    summary.update(native_peak_job_commit_bytes=job.get("worker", {}).get("job_peak_commit_bytes"),
                   model_load_ns=job.get("load_ns"), observed_model=job.get("observed"),
                   sampled_process_tree_peak=job["sampled_visible_tree_peak"], cleanup_verified=job["cleanup_verified"],
                   lease_released=job.get("lease_released"))
    runner.json_file(evidence / "result.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true", help="verify the WAV without loading a model")
    mode.add_argument("--authorize-live", action="store_true", help="authorize the selected contained diagnostic")
    parser.add_argument("--compare", action="store_true", help="compare gain-only pTron and one Realtek take")
    parser.add_argument("--confirm-jarvis-stopped", action="store_true")
    args = parser.parse_args(argv)
    if args.compare and not args.authorize_live:
        parser.error("comparison requires separate --authorize-live")
    if args.authorize_live and (not args.confirm_jarvis_stopped or sys.platform != "win32"
                                or Path(sys.executable) != runner.ROOT / ".venv" / "Scripts" / "python.exe"):
        parser.error("live confirmation requires stopped Jarvis and the Windows project interpreter")
    path = corpus.local_root(Path(os.environ["USERPROFILE"]) / "AppData" / "Local" / TAKE.parent) / TAKE.name
    raw, entry, recording = inspect_take(path)
    if args.inspect:
        print(json.dumps(recording, indent=2))
        return 0
    with runner.exclusive_smoke():
        contract = runner.model_contract()
        if args.compare:
            from benchmarks.stt_characterization import stt_input_comparison
            return stt_input_comparison.compare(path, raw, recording, contract)
        return confirm(path, raw, entry, recording, contract)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, wave.Error, runner.Blocked) as exc:
        print(f"STT confirmation stopped: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
