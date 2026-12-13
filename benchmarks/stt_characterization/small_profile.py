"""Pinned small model profile and entry point for the existing contained worker."""

from functools import partial
import hashlib
import os
from pathlib import Path
import stat
import sys


REPOSITORY = "Systran/faster-whisper-small"
CACHE_REPOSITORY = "models--Systran--faster-whisper-small"
REVISION = "536b0662742c02347bc0e980a01041f333bce120"
PINS = {
    "config.json": {"bytes": 2370, "git_blob_sha1": "e5047537059bd8f182d9ca64c470201585015187"},
    "model.bin": {"bytes": 483546902, "sha256": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"},
    "tokenizer.json": {"bytes": 2203239, "git_blob_sha1": "7818adb6de9fa3064d3ff81226fdd675be1f6344"},
    "vocabulary.txt": {"bytes": 459861, "git_blob_sha1": "c9074644d9d1205686f16d411564729461324b75"},
}


def checked_asset(path, repo, pin, whisper):
    target = path.resolve(strict=True)
    if not target.is_relative_to(repo):
        raise whisper.CharacterizationError("ASSET_MISMATCH")
    size = pin["bytes"]
    if "sha256" in pin:
        hasher, expected = hashlib.sha256(), pin["sha256"]
    else:
        hasher = hashlib.sha1(f"blob {size}\0".encode("ascii"))
        expected = pin["git_blob_sha1"]
    with target.open("rb") as stream:
        info = os.fstat(stream.fileno())
        identity = whisper._stream_identity(stream)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise whisper.CharacterizationError("ASSET_MISMATCH")
        remaining = size
        while remaining:
            chunk = stream.read(min(1 << 20, remaining))
            if not chunk:
                raise whisper.CharacterizationError("ASSET_MISMATCH")
            hasher.update(chunk)
            remaining -= len(chunk)
        if stream.read(1) or whisper._stream_identity(stream) != identity or hasher.hexdigest() != expected:
            raise whisper.CharacterizationError("ASSET_MISMATCH")
    if path.resolve(strict=True) != target:
        raise whisper.CharacterizationError("ASSET_MISMATCH")
    with target.open("rb") as stream:
        if whisper._stream_identity(stream) != identity:
            raise whisper.CharacterizationError("ASSET_MISMATCH")
    return identity


def assets(snapshot, *, whisper):
    path = Path(snapshot)
    if (not path.is_absolute() or path.name != REVISION or path.parent.name != "snapshots"
            or path.parent.parent.name != CACHE_REPOSITORY):
        raise whisper.CharacterizationError("ASSET_MISMATCH")
    try:
        repo = path.parent.parent.resolve(strict=True)
        if path.resolve(strict=True) != repo / "snapshots" / REVISION or {p.name for p in path.iterdir()} != PINS.keys():
            raise whisper.CharacterizationError("ASSET_MISMATCH")
        identities = {name: checked_asset(path / name, repo, pin, whisper) for name, pin in PINS.items()}
    except OSError as exc:
        raise whisper.CharacterizationError("ASSET_MISMATCH") from exc
    return PINS, identities


def worker_profile(whisper):
    return {"REPOSITORY": REPOSITORY, "REVISION": REVISION, "assets": partial(assets, whisper=whisper)}


if __name__ == "__main__":
    if len(sys.argv) != 6 or sys.argv[1:3] != ["--benchmark", "--pipe-handles"]:
        raise SystemExit("Small worker requires the contained benchmark launch.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "isolated_worker"))
    import whisper_characterization as whisper
    import worker

    vars(whisper).update(worker_profile(whisper))
    raise SystemExit(worker.main())
