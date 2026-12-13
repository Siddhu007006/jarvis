"""Interactive local corpus capture and immutable manifest validation."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
from statistics import median
import struct
import threading
import time
from uuid import uuid4
import wave

from benchmarks.stt_characterization.checkpoint2_metrics import (
    CONTRACT, CONTRACT_SHA256, FAST_TRACK_CONTRACT, PROFILES, canonical, contract_digest, normalize, require_contract,
)
from core.isolated_worker import protocol as wire


ROOT = Path(__file__).resolve().parents[2]
SPLITS = ("development", "heldout")
CONDITIONS = ("quiet", "noise")
BLOCK_FRAMES = 1024
VAD_FRAME_SAMPLES = wire.PCM_RATE // 50
VAD_MIN_ACTIVE_FRAMES = 4
MAX_WAV_BYTES = wire.PCM_LIMIT + 4096
MAX_MANIFEST_BYTES = 1 << 20
SPEECH_TARGETS = {"short": (0, 3, "up to 3.000 s"), "long": (6, 10, "6.000 to 10.000 s")}
TOPICS = {
    "command": ("calendar", "downloads folder", "terminal", "calculator", "music player", "settings window",
                "reminder list", "project folder"),
    "conversation": ("the afternoon walk", "the new desk", "the morning meeting", "lunch", "the weather forecast",
                     "the delivery", "the weekend trip", "the library visit"),
    "technical": ("Python test suite", "Git diff", "JSON schema", "SQLite transaction", "Docker container",
                  "PowerShell script", "API response", "Windows subprocess"),
}
PROMPTS = {
    "command": (("Open the {}.", "Show me the {} and leave it open so I can review what changed since yesterday."),
                ("Find the {}.", "Bring up the {} and tell me whether it is ready before you switch to another window.")),
    "conversation": (("I remember {}.", "I wanted to mention {} because it changed how I planned the rest of the day."),
                     ("Let us discuss {}.", "We talked about {} over coffee and agreed to check the details again before leaving.")),
    "technical": (("Check the {}.", "Inspect the {} and explain whether the latest change affects error handling or only the normal output."),
                  ("Review the {}.", "Compare the {} with the earlier version and tell me what to verify before running the integration tests.")),
}
FAST_TRACK_DEVELOPMENT = (
    ("short", "Show the pytest failure and its traceback."),
    ("long", "Review the PowerShell stack trace and identify which dependency stopped the Python process before the integration tests could start."),
    ("long", "Compare the Git branches and explain whether the SQLite migration changes the API response or just its logging."),
)
FAST_TRACK_HELDOUT = (
    ("quiet", "short", (
        ("command", "Set a reminder for tomorrow."), ("conversation", "I can take a look later."),
        ("technical", "Show the Git diff."), ("technical", "Validate the JSON schema."),
    )),
    ("quiet", "long", (
        ("command", "Find the documents I edited yesterday and show me the newest version of each one before closing the folder."),
        ("conversation", "I moved the meeting to the afternoon because the morning train is often late when it rains."),
        ("technical", "Inspect the SQLite transaction and explain why the new row disappears when the application rolls back the change."),
        ("conversation", "The new desk is closer to the window and makes it easier for me to read the notes in the afternoon."),
    )),
    ("noise", "short", (
        ("command", "Open the sound settings."), ("conversation", "Let us try again later."),
        ("technical", "Restart the local Docker container."), ("command", "Show my next reminder."),
    )),
    ("noise", "long", (
        ("command", "Find the notes from the last project meeting and read the items that I marked for follow up."),
        ("conversation", "We left early to avoid traffic and still had enough time to stop for coffee on the way."),
        ("technical", "Check whether the Windows job still contains a child process after the parent reaches its shutdown deadline."),
        ("technical", "Review the API response and confirm that the Python client preserves the error details when the request times out."),
    )),
)


def local_root(value):
    root = Path(value).expanduser().absolute()
    blocked = [ROOT.resolve(), *(Path(p).resolve() for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
                                if (p := os.environ.get(name)))]
    for path in (root, *root.parents):
        if (path.is_symlink() or (path.exists() and getattr(path.stat(), "st_file_attributes", 0) & 0x400)):
            raise ValueError("corpus storage requires an ordinary path without redirects")
    root = root.resolve()
    if (str(root).startswith("\\\\") or any(root.is_relative_to(path) for path in blocked)
            or any(part.casefold().startswith(("onedrive", "dropbox", "google drive", "icloud")) for part in root.parts)):
        raise ValueError("choose a private local directory outside the repository and synced roots")
    if os.name == "nt":
        import ctypes
        drive_type = ctypes.WinDLL("kernel32").GetDriveTypeW
        drive_type.argtypes, drive_type.restype = [ctypes.c_wchar_p], ctypes.c_uint
        if drive_type(root.anchor) not in (2, 3):
            raise ValueError("choose a local fixed or removable drive")
    return root


def bounded_file(path, limit):
    if (path.is_symlink() or not path.is_file() or getattr(path.stat(), "st_file_attributes", 0) & 0x400):
        raise ValueError("expected an ordinary corpus file")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("corpus file exceeds its bound")
    return data


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(bounded_file(path, MAX_MANIFEST_BYTES))


def atomic_json(path, document):
    tmp = path.parent / ("pending-" + uuid4().hex)
    with tmp.open("xb") as f:
        f.write(canonical(document) + b"\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def pcm_check(pcm):
    if not pcm or len(pcm) % 2:
        raise ValueError("PCM must contain complete 16-bit samples")
    check_clip_duration(len(pcm) // 2)
    values = [sample for sample, in struct.iter_unpack("<h", pcm)]
    low, high = min(values), max(values)
    if low == -32768 or high == 32767:
        raise ValueError("capture reaches a PCM clipping limit")
    if not max(abs(low), abs(high)):
        raise ValueError("capture is silent")
    return len(values)


def check_clip_duration(frames):
    if not 0 < frames <= wire.PCM_LIMIT // 2:
        maximum = wire.PCM_LIMIT / (2 * wire.PCM_RATE)
        raise ValueError(f"Clip duration {frames / wire.PCM_RATE:.5f} s is outside the allowed range (more than 0 s, up to {maximum:.3f} s).")


def check_boundaries(frames, speech, length):
    """Validate hard limits and return an advisory when a duration target is missed."""
    check_clip_duration(frames)
    if not isinstance(speech, (tuple, list)) or len(speech) != 2 or any(type(n) is not int for n in speech):
        raise ValueError("Speech timestamps must be a pair of sample offsets.")
    if not 0 <= speech[0] < speech[1] <= frames:
        first, last = (frame / wire.PCM_RATE for frame in speech)
        raise ValueError(f"Speech timestamps {first:.3f} to {last:.3f} s must be ordered and inside the {frames / wire.PCM_RATE:.3f} s clip.")
    minimum, maximum, target = SPEECH_TARGETS[length]
    span = speech[1] - speech[0]
    seconds = span / wire.PCM_RATE
    hard_max = CONTRACT["speech_max_seconds"]
    if span > hard_max * wire.PCM_RATE:
        raise ValueError(f"Speech span {seconds:.5f} s exceeds the hard {hard_max:.3f} s maximum. {length.capitalize()} prompt target is {target}.")
    if not minimum <= seconds <= maximum:
        return f"Speech span {seconds:.3f} s is outside the {length} prompt target ({target})."
    return None


def estimate_speech_boundaries(pcm):
    """Suggest frame offsets using sustained energy above the clip's noise floor."""
    if not 0 < len(pcm) <= wire.PCM_LIMIT or len(pcm) % 2:
        return None
    frame_bytes = VAD_FRAME_SAMPLES * 2
    levels = []
    for offset in range(0, len(pcm), frame_bytes):
        samples = [sample for sample, in struct.iter_unpack("<h", pcm[offset:offset + frame_bytes])]
        count = len(samples)
        mean = sum(samples) / count
        levels.append(math.sqrt(max(0.0, sum(sample * sample for sample in samples) / count - mean * mean)))

    ordered = sorted(levels)
    floor = ordered[(len(ordered) - 1) // 10]
    lower = ordered[(len(ordered) - 1) // 20]
    threshold = max(40.0, 1.35 * floor, floor + 4 * (floor - lower))
    first = last = None
    active_frames = 0
    for index, level in enumerate(levels):
        active_frames = active_frames + 1 if level > threshold else 0
        if active_frames < VAD_MIN_ACTIVE_FRAMES:
            continue
        if first is None:
            first = (index - active_frames + 1) * VAD_FRAME_SAMPLES
        last = min((index + 1) * VAD_FRAME_SAMPLES, len(pcm) // 2)
    return None if first is None else (first, last)


def manual_speech_boundaries(current):
    adjusted = []
    for index, name in enumerate(("First", "Last")):
        previous = f" [{current[index] / wire.PCM_RATE:.3f}]" if current else ""
        value = input(f"{name} speech (seconds from playback start){previous}: ").strip()
        adjusted.append(current[index] if not value and current else round(float(value) * wire.PCM_RATE))
    return tuple(adjusted)


def wav_bytes(pcm):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(wire.PCM_RATE)
        f.writeframes(pcm)
    return stream.getvalue()


def read_clip(directory, entry):
    clip_id = entry["clip_id"]
    if not wire.clip_id_valid(clip_id):
        raise ValueError("invalid opaque clip ID")
    directory = local_root(directory)
    raw = bounded_file(directory / (clip_id + ".wav"), MAX_WAV_BYTES)
    if sha(raw) != entry["wav_sha256"]:
        raise ValueError("WAV digest differs from the manifest")
    with wave.open(io.BytesIO(raw), "rb") as f:
        frames = f.getnframes()
        if (f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getcomptype()) != (1, 2, wire.PCM_RATE, "NONE"):
            raise ValueError("expected mono 16 kHz PCM16 WAV")
        check_clip_duration(frames)
        if frames != entry["frames"]:
            raise ValueError("WAV frame count differs from the manifest")
        pcm = f.readframes(frames)
    if pcm_check(pcm) != frames or sha(pcm) != entry["pcm_sha256"]:
        raise ValueError("decoded audio differs from the manifest")
    check_boundaries(frames, entry["speech_frames"], entry["length"])
    return pcm


def prompts(split, profile="full"):
    if split not in SPLITS:
        raise ValueError("unknown corpus split")
    if profile == "fast-track":
        if split == "development":
            imported = FAST_TRACK_CONTRACT["development_import"]["count"]
            return prompts("development")[:imported] + [
                {"condition": "noise", "category": "technical", "length": length, "reference": text}
                for length, text in FAST_TRACK_DEVELOPMENT]
        return [{"condition": condition, "category": category, "length": length, "reference": text}
                for condition, length, group in FAST_TRACK_HELDOUT for category, text in group]
    topic_indices = range(2) if split == "development" else range(2, 8)
    return [{"condition": condition, "category": category, "length": length,
             "reference": PROMPTS[category][condition_index][length_index].format(terms[index])}
            for condition_index, condition in enumerate(CONDITIONS) for category, terms in TOPICS.items()
            for length_index, length in enumerate(("short", "long")) for index in topic_indices]


def validate_entries(directory, split, entries, *, complete, profile="full"):
    plan = prompts(split, profile)
    if type(entries) is not list or len(entries) > len(plan) or (complete and len(entries) != len(plan)):
        raise ValueError("incorrect corpus allocation")
    ids, digests = set(), set()
    for entry, prompt in zip(entries, plan):
        if (any(entry.get(key) != expected for key, expected in prompt.items())
                or not normalize(entry["reference"]) or not entry.get("microphone")):
            raise ValueError("corpus entry differs from the pinned recording plan")
        read_clip(directory, entry)
        if entry["clip_id"] in ids or entry["pcm_sha256"] in digests:
            raise ValueError("duplicate clip identity or PCM digest")
        ids.add(entry["clip_id"])
        digests.add(entry["pcm_sha256"])
    return ids, digests


def verify_import(manifest, profile):
    if profile != "fast-track" or manifest["split"] != "development":
        return
    imported = manifest.get("imported_development", {})
    count = FAST_TRACK_CONTRACT["development_import"]["count"]
    entries = manifest["entries"][:count]
    if (len(entries) != count or imported.get("count") != count or imported.get("source_contract") != CONTRACT_SHA256
            or not wire.clip_id_valid(imported.get("source_corpus_id"))
            or imported.get("entries_sha256") != sha(canonical(entries))):
        raise ValueError("fast-track development must preserve the five imported takes and their annotations")


def sealed(root, split, profile="full"):
    directory = root / split
    if local_root(directory) != directory:
        raise ValueError("redirected corpus split")
    doc = read_json(directory / "sealed.json")
    payload = doc["manifest"]
    if (doc["sha256"] != sha(canonical(payload)) or payload["contract"] != contract_digest(profile)
            or payload["split"] != split or not wire.clip_id_valid(payload["corpus_id"])):
        raise ValueError("invalid sealed corpus checksum or identity")
    ids, digests = validate_entries(directory, split, payload["entries"], complete=True, profile=profile)
    verify_import(payload, profile)
    return doc, ids, digests


def load_corpus(root, profile="full"):
    development, dev_ids, dev_pcm = sealed(root, "development", profile)
    heldout, held_ids, held_pcm = sealed(root, "heldout", profile)
    if dev_ids & held_ids or dev_pcm & held_pcm:
        raise ValueError("development and held-out corpus leak into each other")
    return development, heldout


def read_draft(directory, split, profile="full"):
    path = directory / "draft.json"
    digest = contract_digest(profile)
    if not path.exists():
        return {"corpus_id": uuid4().hex, "split": split, "contract": digest, "entries": []}
    draft = read_json(path)
    if draft["contract"] != digest or draft["split"] != split or not wire.clip_id_valid(draft["corpus_id"]):
        raise ValueError("draft does not match the recording contract")
    validate_entries(directory, split, draft["entries"], complete=False, profile=profile)
    verify_import(draft, profile)
    return draft


def reuse_development(source_root, target_root):
    source = local_root(source_root)
    target = local_root(target_root)
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("choose a separate fast-track corpus directory")
    count = FAST_TRACK_CONTRACT["development_import"]["count"]
    source_dir, target_dir = (local_root(root / "development") for root in (source, target))
    original = read_draft(source_dir, "development")
    entries = original["entries"][:count]
    if len(entries) != count:
        raise ValueError(f"the original development draft must contain {count} accepted takes")
    draft = read_draft(target_dir, "development", "fast-track")
    provenance = {"source_contract": CONTRACT_SHA256, "source_corpus_id": original["corpus_id"],
                  "count": count, "entries_sha256": sha(canonical(entries))}
    if draft["entries"]:
        if draft.get("imported_development") != provenance or draft["entries"][:count] != entries:
            raise ValueError("fast-track draft differs from the original accepted takes")
        return
    if (target_dir / "sealed.json").exists():
        raise ValueError("fast-track development is already sealed")
    target_dir.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        name = entry["clip_id"] + ".wav"
        raw = bounded_file(source_dir / name, MAX_WAV_BYTES)
        path = target_dir / name
        if sha(raw) != entry["wav_sha256"] or (path.exists() and bounded_file(path, MAX_WAV_BYTES) != raw):
            raise ValueError("accepted WAV differs from its original bytes")
        if not path.exists():
            pending = target_dir / ("pending-" + uuid4().hex)
            with pending.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            pending.rename(path)
    validate_entries(target_dir, "development", entries, complete=False, profile="fast-track")
    draft.update(entries=entries, imported_development=provenance)
    atomic_json(target_dir / "draft.json", draft)


def record_session(root, split, step, tell=print, *, profile="full"):
    directory = local_root(root / split)
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / "sealed.json").exists():
        raise ValueError("this corpus split is sealed")
    draft = read_draft(directory, split, profile)
    if profile == "fast-track" and split == "development" and "imported_development" not in draft:
        raise ValueError("reuse the five accepted takes with --reuse-development on the first fast-track recording")
    plan = prompts(split, profile)
    tell(f"{split}: {len(draft['entries'])}/{len(plan)} accepted")
    for prompt in plan[len(draft["entries"]):]:
        result = step(prompt)
        if result is None:
            return len(draft["entries"])
        pcm, speech, microphone = result
        frames = pcm_check(pcm)
        check_boundaries(frames, speech, prompt["length"])
        digest = sha(pcm)
        if any(entry["pcm_sha256"] == digest for entry in draft["entries"]):
            raise ValueError("duplicate take, resume and record a fresh clip")
        raw = wav_bytes(pcm)
        clip_id = uuid4().hex
        with (directory / (clip_id + ".wav")).open("xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        draft["entries"].append({**prompt, "clip_id": clip_id, "frames": frames, "speech_frames": list(speech),
                                 "microphone": microphone, "pcm_sha256": digest, "wav_sha256": sha(raw)})
        atomic_json(directory / "draft.json", draft)
        tell(f"{split}: {len(draft['entries'])}/{len(plan)} accepted")
    return len(draft["entries"])


def report_duration_coverage(entries, tell):
    for condition in CONDITIONS:
        for category in TOPICS:
            group = [entry for entry in entries if (entry["condition"], entry["category"]) == (condition, category)]
            durations = {length: [(entry["speech_frames"][1] - entry["speech_frames"][0]) / wire.PCM_RATE
                                  for entry in group if entry["length"] == length] for length in SPEECH_TARGETS}
            if not all(durations.values()):
                continue
            short, long = durations["short"], durations["long"]
            tell(f"{condition} / {category}: short median {median(short):.3f} s; long median {median(long):.3f} s.")
            if max(short) >= min(long):
                tell("Warning: observed short and long durations overlap or are reversed. The corpus retains the intended prompt labels.")


def seal(root, split, *, tell=None, profile="full"):
    directory = local_root(root / split)
    path = directory / "sealed.json"
    if path.exists():
        return sealed(root, split, profile)[0]["sha256"]
    draft = read_draft(directory, split, profile)
    own_ids, own_pcm = validate_entries(directory, split, draft["entries"], complete=True, profile=profile)
    other = SPLITS[1 - SPLITS.index(split)]
    if (root / other / "sealed.json").exists():
        _, other_ids, other_pcm = sealed(root, other, profile)
        if own_ids & other_ids or own_pcm & other_pcm:
            raise ValueError("corpus splits overlap")
    digest = sha(canonical(draft))
    if tell is not None:
        report_duration_coverage(draft["entries"], tell)
    atomic_json(path, {"sha256": digest, "manifest": draft})
    return digest


def capture(device):
    import msvcrt
    import sounddevice as sd

    pcm = bytearray()
    ready = threading.Event()
    errors = []

    def take(data, frames, _when, status):
        if status or len(data) != frames * 2:
            errors.append(True)
            raise sd.CallbackAbort
        remaining = wire.PCM_LIMIT - len(pcm)
        pcm.extend(bytes(data)[:remaining])
        if len(pcm) >= wire.PCM_LIMIT:
            raise sd.CallbackStop

    with sd.RawInputStream(device=device, samplerate=wire.PCM_RATE, channels=1, dtype="int16",
                           blocksize=BLOCK_FRAMES, callback=take, finished_callback=ready.set):
        cutoff = time.monotonic() + 12
        while not ready.wait(.03) and time.monotonic() < cutoff:
            if msvcrt.kbhit() and msvcrt.getwch() in ("\r", "\x03"):
                break
    if errors:
        raise ValueError("microphone reported dropped or malformed audio")
    return bytes(pcm)


def guided(device, microphone, room):
    import winsound

    def step(prompt):
        print(f"{prompt['condition']} / {prompt['length']}\n{prompt['reference']}")
        while True:
            start = input("Enter starts recording. Q saves progress and exits: ").strip().casefold()
            if start == "q":
                return None
            if start:
                continue
            print("Recording. Press Enter to stop. The limit is 12 seconds.", flush=True)
            try:
                pcm = capture(device)
                frames = pcm_check(pcm)
                playback = wav_bytes(pcm)
                print(f"Captured {frames / wire.PCM_RATE:.2f} seconds.")
            except (ValueError, OverflowError) as exc:
                print(f"Retake required. {exc}")
                continue

            speech = estimate_speech_boundaries(pcm)
            label = "Detected"
            winsound.PlaySound(playback, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            while True:
                issue = None
                if speech is None:
                    print("No sustained speech boundary detected. Press R to retake or M to enter valid timestamps.")
                else:
                    first, last = (frame / wire.PCM_RATE for frame in speech)
                    print(f"{label} speech: {first:.3f} to {last:.3f} seconds (span {last - first:.3f} seconds).")
                    try:
                        warning = check_boundaries(frames, speech, prompt["length"])
                        if warning:
                            print(f"Warning: {warning} Press A to keep this natural take in its intended stratum.")
                    except ValueError as exc:
                        issue = exc
                        print(f"Cannot accept these timestamps. {exc}")
                answer = input("A confirms take and timestamps, M edits, P replays, R retakes, Q saves progress and exits: ").strip().casefold()
                if answer == "q":
                    return None
                if answer == "r":
                    break
                if answer == "p":
                    winsound.PlaySound(playback, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
                    continue
                try:
                    if answer == "m" or (answer == "a" and speech is None):
                        corrected = manual_speech_boundaries(speech)
                        check_boundaries(frames, corrected, prompt["length"])
                        speech, label = corrected, "Manual"
                    elif answer == "a":
                        if issue is not None:
                            continue
                        return pcm, speech, {**microphone, "setup": room}
                except (ValueError, OverflowError) as exc:
                    print(f"Check the speech timestamps and edit or retake. {exc}")
    return step


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("plan", "record", "seal"))
    p.add_argument("--root")
    p.add_argument("--split", choices=SPLITS)
    p.add_argument("--profile", choices=PROFILES, default="full")
    p.add_argument("--contract")
    p.add_argument("--reuse-development", metavar="ORIGINAL_CORPUS")
    p.add_argument("--confirm-pilot-reviewed", action="store_true")
    p.add_argument("--confirm-private-owner-session", action="store_true")
    args = p.parse_args(argv)
    if args.mode == "plan":
        print(json.dumps({"sha256": contract_digest(args.profile), "contract": PROFILES[args.profile]}, indent=2))
        return 0
    if not (args.root and args.split and args.confirm_private_owner_session):
        p.error("root, split and explicit owner session confirmation are required")
    if args.reuse_development and (args.profile, args.mode, args.split) != ("fast-track", "record", "development"):
        p.error("--reuse-development is used only when recording the fast-track development split")
    if args.profile == "fast-track" and args.split == "heldout" and not args.confirm_pilot_reviewed:
        p.error("fast-track held-out work requires the separately authorized pilot to have been reviewed")
    require_contract(args.contract, args.profile)
    root = local_root(args.root)
    from benchmarks.stt_characterization.run_smoke import exclusive_smoke
    with exclusive_smoke():
        if args.mode == "seal":
            print(f"Sealed {args.split} {seal(root, args.split, tell=print, profile=args.profile)}")
            return 0
        if args.reuse_development:
            reuse_development(args.reuse_development, root)
        import sounddevice as sd

        devices = sd.query_devices()
        options = {i: info for i, info in enumerate(devices) if info["max_input_channels"] >= 1}
        for index, info in options.items():
            print(f"{index} {info['name']}")
        device = int(input("Microphone number: "))
        if device not in options:
            raise ValueError("select a listed input device")
        sd.check_input_settings(device=device, samplerate=wire.PCM_RATE, channels=1, dtype="int16")
        setup = input("Gain, enhancements, distance and noise source notes (no personal details): ").strip()
        if not setup or len(setup) > 256:
            raise ValueError("provide a setup label of at most 256 characters")
        microphone = {"name": options[device]["name"], "host_api": sd.query_hostapis(options[device]["hostapi"])["name"],
                      "rate_hz": wire.PCM_RATE, "block_frames": BLOCK_FRAMES}
        record_session(root, args.split, guided(device, microphone, setup), profile=args.profile)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Recording interrupted. Resume from the last accepted take.")
        raise SystemExit(130)
