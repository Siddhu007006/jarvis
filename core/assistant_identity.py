"""Persistent, configurable assistant identity and validated local wake assets.

The stable ID is machine/application identity; display and wake names are user
configuration. Conversation storage must never be keyed by either mutable name.
"""

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading


CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "assistant_identity.json"
log = logging.getLogger(__name__)
DEFAULT_IDENTITY = {
    "schema_version": 1,
    "assistant_id": "mk37-assistant",
    "display_name": "Jarvis",
    "name_aliases": [],
    "wake_word": "jarvis",
    "wake_aliases": ["hey jarvis", "okay jarvis"],
    "wake_model": {"provider": "vosk", "model_id": "vosk-small-en-us", "path": "", "manifest": {}},
    "previous_wake_model": None,
}
_write_lock = threading.RLock()
_cache_lock = threading.Lock()
_identity_cache = None
_identity_mtime = None
_TOKEN = re.compile(r"^[^\x00-\x1f\x7f]{1,64}$")
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")


@dataclass(frozen=True)
class AssistantIdentity:
    assistant_id: str
    display_name: str
    name_aliases: tuple[str, ...]
    wake_word: str
    wake_aliases: tuple[str, ...]
    wake_model: dict

    @property
    def wake_phrases(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.wake_word.casefold(), *(x.casefold() for x in self.wake_aliases))))


def _clean_label(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = " ".join(value.split()).strip()
    if not _TOKEN.fullmatch(value):
        raise ValueError(f"{field} must contain 1 to 64 printable characters")
    return value


def _aliases(value, field):
    if not isinstance(value, list) or len(value) > 16:
        raise ValueError(f"{field} must be a list of at most 16 phrases")
    result = []
    seen = set()
    for item in value:
        label = _clean_label(item, field)
        key = label.casefold()
        if key not in seen:
            result.append(label)
            seen.add(key)
    return tuple(result)


def _model_spec(value):
    if not isinstance(value, dict):
        raise ValueError("wake_model must be an object")
    provider = str(value.get("provider", "vosk")).strip().casefold()
    # Only Vosk has an installed runtime adapter today. Unknown adapters fail
    # closed instead of silently running a different recognizer.
    if provider != "vosk":
        raise ValueError(f"Unsupported wake model provider: {provider}")
    model_id = str(value.get("model_id", "")).strip()
    if not _MODEL_ID.fullmatch(model_id):
        raise ValueError("wake_model.model_id is invalid")
    raw_path = value.get("path", "")
    if not isinstance(raw_path, str):
        raise ValueError("wake_model.path must be text")
    if raw_path.startswith(("\\\\", "//")):
        raise ValueError("network wake-model paths are not allowed")
    manifest = value.get("manifest", {})
    if not isinstance(manifest, dict) or len(manifest) > 100000:
        raise ValueError("wake-model manifest is invalid")
    for name, digest in manifest.items():
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError("wake-model manifest entries must be safe relative paths with SHA-256 values")
    return {"provider": provider, "model_id": model_id, "path": raw_path, "manifest": dict(manifest)}


def identity_from_mapping(data) -> AssistantIdentity:
    if not isinstance(data, dict):
        raise ValueError("assistant identity must be an object")
    assistant_id = str(data.get("assistant_id", DEFAULT_IDENTITY["assistant_id"]))
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", assistant_id):
        raise ValueError("assistant_id must be a stable lowercase identifier")
    previous = data.get("previous_wake_model")
    if previous is not None:
        _model_spec(previous)
    return AssistantIdentity(
        assistant_id=assistant_id,
        display_name=_clean_label(data.get("display_name", "Jarvis"), "display_name"),
        name_aliases=_aliases(data.get("name_aliases", []), "name_aliases"),
        wake_word=_clean_label(data.get("wake_word", "jarvis"), "wake_word"),
        wake_aliases=_aliases(data.get("wake_aliases", []), "wake_aliases"),
        wake_model=_model_spec(data.get("wake_model", DEFAULT_IDENTITY["wake_model"])),
    )


def get_identity() -> AssistantIdentity:
    """Cache the small configuration by timestamp; external edits become visible immediately."""
    global _identity_cache, _identity_mtime
    with _cache_lock:
        try:
            mtime = CONFIG_PATH.stat().st_mtime_ns
            if _identity_cache is not None and _identity_mtime == mtime:
                return _identity_cache
            current = identity_from_mapping(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
            _identity_mtime = mtime
        except FileNotFoundError:
            current = identity_from_mapping(DEFAULT_IDENTITY)
            _identity_mtime = None
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            log.warning("Assistant identity configuration is invalid; defaults are active (%s).",
                        type(exc).__name__)
            current = identity_from_mapping(DEFAULT_IDENTITY)
            _identity_mtime = None
        _identity_cache = current
        return current


def assistant_name() -> str:
    return get_identity().display_name


def personalize_prompt(text: str, identity: AssistantIdentity | None = None) -> str:
    identity = identity or get_identity()
    text = re.sub(r"(?i)\bjarvis\b", lambda _match: identity.display_name, text)
    aliases = ", ".join(identity.name_aliases) or "none configured"
    return (f"Stable assistant identity: {identity.assistant_id}. Display name: {identity.display_name}. "
            f"Recognized name aliases: {aliases}. Wake phrase: {identity.wake_word}.\n\n{text}")


def _read_config(path=None):
    path = path or CONFIG_PATH
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = dict(DEFAULT_IDENTITY)
    if not isinstance(raw, dict):
        raise ValueError("assistant identity configuration must be a JSON object")
    merged = dict(DEFAULT_IDENTITY)
    merged.update(raw)
    identity_from_mapping(merged)
    return merged


def _atomic_write(data, path=None):
    path = path or CONFIG_PATH
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def update_identity(*, display_name=None, name_aliases=None, wake_word=None, wake_aliases=None, path=None):
    """Persist name and wake settings without changing stable ID or wake assets."""
    with _write_lock:
        data = _read_config(path)
        if display_name is not None:
            data["display_name"] = display_name
        if name_aliases is not None:
            data["name_aliases"] = name_aliases
        if wake_word is not None:
            data["wake_word"] = wake_word
        if wake_aliases is not None:
            data["wake_aliases"] = wake_aliases
        identity_from_mapping(data)
        _atomic_write(data, path)
    return identity_from_mapping(data)


def build_model_manifest(model_path):
    """Hash every regular file in a local Vosk asset directory for replacement review."""
    root = Path(model_path).resolve(strict=True)
    if not root.is_dir() or str(root).startswith("\\\\"):
        raise ValueError("wake model must be a local directory")
    result = {}
    for item in sorted(root.rglob("*")):
        if item.is_symlink():
            raise ValueError("wake-model assets may not contain symlinks")
        if item.is_file():
            relative = item.relative_to(root).as_posix()
            sha = hashlib.sha256()
            with item.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    sha.update(chunk)
            result[relative] = sha.hexdigest()
    _check_vosk_layout(root)
    return result


def _check_vosk_layout(root):
    if not (root / "am" / "final.mdl").is_file() or not (root / "conf" / "model.conf").is_file():
        raise ValueError("directory is not a complete supported Vosk model")


def validate_wake_model(candidate):
    """Verify local model layout and full-file manifest before activating a model."""
    spec = _model_spec(candidate)
    if not spec["path"] or not spec["manifest"]:
        raise ValueError("replacement wake models require a local path and complete SHA-256 manifest")
    if not Path(spec["path"]).is_absolute():
        raise ValueError("replacement wake-model path must be absolute")
    candidate_path = Path(spec["path"])
    if candidate_path.is_symlink():
        raise ValueError("wake-model root may not be a symlink")
    root = candidate_path.resolve(strict=True)
    if str(root).startswith("\\\\"):
        raise ValueError("network wake-model paths are not allowed")
    observed = build_model_manifest(root)
    if observed != spec["manifest"]:
        raise ValueError("wake-model asset manifest does not match the candidate files")
    return {**spec, "path": str(root)}


def validate_active_wake_model(spec):
    """Recheck pinned assets before loading; legacy unpinned defaults remain supported."""
    if spec.get("manifest"):
        return validate_wake_model(spec)
    path = spec.get("path")
    if path:
        root = Path(path)
        if root.is_symlink() or any(item.is_symlink() for item in root.rglob("*")):
            raise ValueError("wake-model assets may not contain symlinks")
        _check_vosk_layout(root)
    return spec


def replace_wake_model(candidate, *, path=None):
    """Atomically activate a verified model and retain the previous descriptor for rollback."""
    validated = validate_wake_model(candidate)
    with _write_lock:
        data = _read_config(path)
        current = data.get("wake_model", DEFAULT_IDENTITY["wake_model"])
        data["previous_wake_model"] = current
        data["wake_model"] = validated
        _atomic_write(data, path)
    return validated


def rollback_wake_model(failed_model_id, *, path=None):
    """Roll back only the still-active failed model; never overwrite a newer selection."""
    with _write_lock:
        data = _read_config(path)
        active = data.get("wake_model", {})
        previous = data.get("previous_wake_model")
        if active.get("model_id") != failed_model_id or not isinstance(previous, dict):
            return None
        data["wake_model"] = previous
        data["previous_wake_model"] = None
        _atomic_write(data, path)
        return _model_spec(previous)


def resolve_wake_model_path(spec=None):
    """Resolve a configured local model or the existing small-English cache locations."""
    spec = spec or get_identity().wake_model
    validate_active_wake_model(spec)
    if spec.get("path"):
        root = Path(spec["path"])
        _check_vosk_layout(root)
        return root
    roots = [CONFIG_PATH.resolve().parents[1] / "resources", Path.home() / "AppData/Local/vosk", Path.home() / ".cache/vosk"]
    configured = os.environ.get("VOSK_MODEL_PATH")
    if configured and not configured.startswith(("\\\\", "//")):
        roots.insert(0, Path(configured))
    for root in roots:
        candidates = [root] if root.name.startswith("vosk-model-small-en-us-") else sorted(root.glob("vosk-model-small-en-us-*"))
        for candidate in candidates:
            if (candidate / "am/final.mdl").is_file() and (candidate / "conf/model.conf").is_file():
                return candidate
    return None


def load_vosk_model(path_resolver=resolve_wake_model_path, *, allow_legacy_default_fallback=False):
    """Load the selected, integrity-checked model and roll back a failed replacement once."""
    from vosk import Model
    selected = get_identity()
    spec = selected.wake_model
    try:
        path = path_resolver(spec)
    except Exception:
        fallback = rollback_wake_model(spec["model_id"])
        if fallback is None:
            raise
        fallback_path = path_resolver(fallback)
        if fallback_path is None:
            raise FileNotFoundError("Previous wake model is unavailable after rollback.")
        return Model(model_path=str(fallback_path)), get_identity()
    if path is None:
        fallback = rollback_wake_model(spec["model_id"])
        if fallback is not None:
            fallback_path = path_resolver(fallback)
            if fallback_path is None:
                raise FileNotFoundError("Previous wake model is unavailable after rollback.")
            return Model(model_path=str(fallback_path)), get_identity()
        if allow_legacy_default_fallback and spec["model_id"] == DEFAULT_IDENTITY["wake_model"]["model_id"] and not spec["path"]:
            return Model(lang="en-us"), selected
        raise FileNotFoundError("No cached local wake model was found.")
    try:
        return Model(model_path=str(path)), selected
    except Exception:
        fallback = rollback_wake_model(spec["model_id"])
        if fallback is None:
            raise
        fallback_path = path_resolver(fallback)
        if fallback_path is None:
            raise FileNotFoundError("Previous wake model is unavailable after rollback.")
        return Model(model_path=str(fallback_path)), get_identity()


