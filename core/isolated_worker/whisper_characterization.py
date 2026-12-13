"""Offline model and fixed synthetic fixture for the 1B diagnostic worker."""

from __future__ import annotations

import base64
from functools import lru_cache
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import stat
import sys
import time

REPOSITORY = "Systran/faster-whisper-base"
CACHE_REPOSITORY = "models--Systran--faster-whisper-base"
REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
ASSETS = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
PACKAGES = ("faster-whisper", "ctranslate2", "tokenizers", "numpy", "av", "huggingface-hub")
FIXTURE_SHA256 = "e4a0211a22769bd06941dcc6c7196696acbddef549887dddbc04a6f2c903271f"
FIXTURE_BYTES = 66_220
EXPECTED_PHRASE = "the blue lantern is on the table"
MODEL_ARGS = {"device": "cpu", "compute_type": "int8", "device_index": 0,
              "cpu_threads": 1, "num_workers": 1, "local_files_only": True,
              "use_auth_token": False, "max_queued_batches": 1}
DECODE_ARGS = {"language": "en", "task": "transcribe", "beam_size": 1, "temperature": 0.0,
               "vad_filter": False, "condition_on_previous_text": False,
               "max_new_tokens": 64, "without_timestamps": True, "word_timestamps": False}


class CharacterizationError(RuntimeError):
    """Bounded status emitted on a model operation failure."""


def offline():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
                      DO_NOT_TRACK="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                      OPENBLAS_NUM_THREADS="1")


def cache_snapshot():
    home = Path(os.environ.get("HF_HOME") or
                Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "huggingface")
    cache = Path(os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE") or home / "hub")
    return (cache / CACHE_REPOSITORY / "snapshots" / REVISION).absolute()


def digest(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@lru_cache(maxsize=1)
def _windows_file_id():
    import ctypes
    from ctypes import wintypes
    import msvcrt

    class FileId(ctypes.Structure):
        _fields_ = [("volume", ctypes.c_uint64), ("file_id", ctypes.c_ubyte * 16)]

    get = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    get.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    get.restype = wintypes.BOOL

    def query(fd):
        info = FileId()
        if not get(msvcrt.get_osfhandle(fd), 18, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (info.volume, bytes(info.file_id).hex())

    return query


def _stream_identity(stream):
    fd = stream.fileno()
    info = os.fstat(fd)
    native_id = _windows_file_id()(fd) if os.name == "nt" else ()
    return (*_file_identity(info), *native_id)


def _hash_asset(path, repo):
    target = path.resolve(strict=True)
    if not target.is_relative_to(repo):
        raise CharacterizationError("ASSET_MISMATCH")
    hasher = hashlib.sha256()
    with target.open("rb") as stream:
        before = os.fstat(stream.fileno())
        identity = _stream_identity(stream)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 200_000_000:
            raise CharacterizationError("ASSET_MISMATCH")
        # Read at most the original size and one extra byte. Growth never
        # turns fingerprinting into an unbounded read.
        remaining = before.st_size
        while remaining:
            chunk = stream.read(min(1 << 20, remaining))
            if not chunk:
                raise CharacterizationError("ASSET_MISMATCH")
            hasher.update(chunk)
            remaining -= len(chunk)
        if stream.read(1) or _stream_identity(stream) != identity:
            raise CharacterizationError("ASSET_MISMATCH")
    if path.resolve(strict=True) != target:
        raise CharacterizationError("ASSET_MISMATCH")
    with target.open("rb") as current:
        if _stream_identity(current) != identity:
            raise CharacterizationError("ASSET_MISMATCH")
    return {"bytes": before.st_size, "sha256": hasher.hexdigest()}, identity


def assets(snapshot):
    path = Path(snapshot)
    if (not path.is_absolute() or path.name != REVISION or path.parent.name != "snapshots"
            or path.parent.parent.name != CACHE_REPOSITORY):
        raise CharacterizationError("ASSET_MISMATCH")
    try:
        repo = path.parent.parent.resolve(strict=True)
        if path.resolve(strict=True) != repo / "snapshots" / REVISION:
            raise CharacterizationError("ASSET_MISMATCH")
        # This pinned cache revision has this exact bundle. In particular,
        # reject an absent tokenizer before the library can resolve one online.
        if {entry.name for entry in path.iterdir()} != set(ASSETS):
            raise CharacterizationError("ASSET_MISMATCH")
        identities, contents = {}, {}
        for name in ASSETS:
            contents[name], identities[name] = _hash_asset(path / name, repo)
    except OSError as exc:
        raise CharacterizationError("ASSET_MISMATCH") from exc
    return contents, identities


def requested(snapshot, *, benchmark=False):
    contents, identities = assets(snapshot)
    contract = {
        "schema": "mk37-b2b-1b-request-v1", "repository": REPOSITORY, "revision": REVISION,
        "assets": contents, "preprocessor_config": "absent_use_package_defaults",
        "python": platform.python_version(), "architecture": platform.machine(),
        "packages": {name: version(name) for name in PACKAGES},
        "model": MODEL_ARGS, "decode": DECODE_ARGS,
        "fixture": {"sha256": FIXTURE_SHA256, "encoding": "pcm_s16le", "rate_hz": 16000, "channels": 1},
    }
    if benchmark:
        contract["schema"] = "mk37-b2b-2-request-v1"
        del contract["fixture"]
    return contract, identities


def fixture_pcm():
    fixture = Path(__file__).resolve().parents[2] / "benchmarks" / "stt_characterization" / "fixture_pcm.b64"
    with fixture.open("rb") as stream:
        encoded = stream.read(128_001)
    if len(encoded) > 128_000:
        raise CharacterizationError("ASSET_MISMATCH")
    try:
        pcm = base64.b64decode(encoded.strip(), validate=True)
    except ValueError as exc:
        raise CharacterizationError("ASSET_MISMATCH") from exc
    if len(pcm) != FIXTURE_BYTES or hashlib.sha256(pcm).hexdigest() != FIXTURE_SHA256:
        raise CharacterizationError("ASSET_MISMATCH")
    return pcm


def exception_code(error, fallback):
    if isinstance(error, MemoryError) or getattr(error, "winerror", None) in (8, 14, 1455):
        return "NATIVE_ALLOCATION_FAILED"
    return fallback


def observed_fingerprint(requested_digest, effective, *, benchmark=False):
    schema = "mk37-b2b-2-observed-v1" if benchmark else "mk37-b2b-1b-observed-v1"
    return digest({"schema": schema, "requested": requested_digest, "effective": effective})


class WhisperExperiment:
    def __init__(self, *, benchmark=False):
        self.model = None
        self.snapshot = None
        self.original = None
        self.transcribed = False
        self.benchmark = benchmark

    def load(self, snapshot, fingerprint):
        if self.model is not None:
            raise CharacterizationError("PROTOCOL_ERROR")
        offline()
        contract, identities = requested(snapshot, benchmark=self.benchmark)
        if digest(contract) != fingerprint:
            raise CharacterizationError("ASSET_MISMATCH")
        if not self.benchmark:
            fixture_pcm()
        started = time.monotonic_ns()
        try:
            import ctranslate2
            from faster_whisper import WhisperModel

            if "int8" not in ctranslate2.get_supported_compute_types("cpu"):
                raise CharacterizationError("RUNTIME_UNSUPPORTED")
            model = WhisperModel(snapshot, **MODEL_ARGS)
            backend = model.model
            effective = {"device": backend.device, "compute_type": backend.compute_type,
                         "device_index": list(backend.device_index), "num_workers": backend.num_workers,
                         "sampling_rate": model.feature_extractor.sampling_rate}
            if (not backend.model_is_loaded or effective["device"] != "cpu"
                    or effective["compute_type"] not in ("int8", "int8_float32")
                    or effective["num_workers"] != 1 or effective["sampling_rate"] != 16000):
                raise CharacterizationError("RUNTIME_UNSUPPORTED")
        except CharacterizationError:
            raise
        except Exception as exc:
            raise CharacterizationError(exception_code(exc, "MODEL_LOAD_FAILED")) from exc
        elapsed = time.monotonic_ns() - started
        if assets(snapshot) != (contract["assets"], identities):
            raise CharacterizationError("ASSET_MISMATCH")
        self.snapshot, self.original = snapshot, (contract["assets"], identities)
        self.model = model
        return {"op": "LOAD_MODEL", "effective": effective, "elapsed_ns": elapsed,
                "observed": observed_fingerprint(fingerprint, effective, benchmark=self.benchmark)}

    def transcribe(self, supplied_digest):
        if self.model is None or self.transcribed or self.benchmark:
            raise CharacterizationError("PROTOCOL_ERROR")
        if supplied_digest != FIXTURE_SHA256:
            raise CharacterizationError("ASSET_MISMATCH")
        started = time.monotonic_ns()
        self.transcribed = True
        try:
            import numpy

            pcm = numpy.frombuffer(fixture_pcm(), dtype="<i2").astype(numpy.float32) / 32768.0
            stream, _info = self.model.transcribe(pcm, **DECODE_ARGS)
            segments = list(stream)
            text = " ".join(segment.text.strip() for segment in segments).strip()
            if not text or len(text) > 512 or not 0 < len(segments) <= 64:
                raise CharacterizationError("DECODE_FAILED")
        except CharacterizationError:
            raise
        except Exception as exc:
            raise CharacterizationError(exception_code(exc, "DECODE_FAILED")) from exc
        if assets(self.snapshot) != self.original:
            raise CharacterizationError("ASSET_MISMATCH")
        return {"op": "TRANSCRIBE_FIXTURE", "text": text, "segments": len(segments),
                "elapsed_ns": time.monotonic_ns() - started}

    def transcribe_audio(self, pcm_bytes):
        if self.model is None or not self.benchmark:
            raise CharacterizationError("PROTOCOL_ERROR")
        started = time.monotonic_ns()
        try:
            import numpy

            pcm = numpy.frombuffer(pcm_bytes, dtype="<i2").astype(numpy.float32) / 32768.0
            stream, _info = self.model.transcribe(pcm, **DECODE_ARGS)
            parts = []
            characters = 0
            for segment in stream:
                part = segment.text.strip()
                characters += len(part) + bool(parts)
                if len(parts) == 64 or characters > 4096:
                    raise CharacterizationError("DECODE_FAILED")
                parts.append(part)
            text = " ".join(parts).strip()
        except CharacterizationError:
            raise
        except Exception as exc:
            raise CharacterizationError(exception_code(exc, "DECODE_FAILED")) from exc
        decoded = time.monotonic_ns()
        if assets(self.snapshot) != self.original:
            raise CharacterizationError("ASSET_MISMATCH")
        finished = time.monotonic_ns()
        return {"text": text, "segments": len(parts), "elapsed_ns": finished - started,
                "decode_ns": decoded - started, "integrity_ns": finished - decoded}
