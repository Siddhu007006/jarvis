"""Read-only, bounded file-cleanup inspection and approval proposal builder.

This module never moves, deletes, or writes scanned files. The generated approval
describes a future move to the Windows Recycle Bin; Stage C dispatch is absent.
Only Downloads and the explicitly mapped default Chrome/Edge cache directories
are eligible for inspection.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

from core.approval import ApprovalRequest, ApprovalState
from core.execution_outcome import (
    ExecutionOutcome, ExecutionPhase, ExecutionSignal, ExecutionStatus,
    StepExecutionOutcome, StepExecutionStatus, VerificationStatus,
)
from core.task_contract import (
    ActionClassification, ExecutionLocation, TaskRecord, TaskStep, TaskState,
)
from core.task_lifecycle_adapter import TaskLifecycleAdapter
from core.voice_approval import (
    ApprovalInspectionItem, ApprovalPresentation, ProposalClarificationRequired,
)


RECYCLE_BIN_OPERATION = "file_cleanup_recycle_bin"
POLICY_VERSION = "file-cleanup-readonly-proposal-v1"
_ROOT_ORDER = ("downloads", "chrome_cache", "edge_cache")
_ROOT_LABELS = {
    "downloads": "Downloads",
    "chrome_cache": "Google Chrome default profile cache",
    "edge_cache": "Microsoft Edge default profile cache",
}
_MAX_ENTRIES = 5000
_MAX_MANIFEST_ITEMS = 1000
_MAX_HASH_FILE_BYTES = 128 * 1024 * 1024
_MAX_HASH_BYTES = 512 * 1024 * 1024
_HASH_CHUNK_BYTES = 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class CleanupRequestError(ValueError):
    """A matched cleanup request could not be safely represented."""


@dataclass(frozen=True)
class CleanupSelection:
    roots: tuple[str, ...] = _ROOT_ORDER
    include_duplicates: bool = True
    include_cache: bool = True

    def __post_init__(self):
        roots = tuple(self.roots)
        if not roots or any(root not in _ROOT_ORDER for root in roots):
            raise ValueError("cleanup selection contains an unsupported inspection root")
        if len(set(roots)) != len(roots):
            raise ValueError("cleanup roots must be unique")
        object.__setattr__(self, "roots", tuple(root for root in _ROOT_ORDER if root in roots))
        if not isinstance(self.include_duplicates, bool) or not isinstance(self.include_cache, bool):
            raise ValueError("cleanup candidate class selections must be booleans")
        if not self.include_duplicates and not self.include_cache:
            raise ValueError("cleanup selection must include a supported candidate class")


@dataclass(frozen=True)
class CleanupQuery:
    matched: bool
    selection: CleanupSelection | None = None
    refusal: str | None = None


@dataclass(frozen=True)
class FileRoot:
    key: str
    label: str
    path: Path

    def __post_init__(self):
        if self.key not in _ROOT_ORDER:
            raise ValueError("file root key is not allow-listed")
        if not isinstance(self.label, str) or not self.label.strip() or len(self.label) > 100:
            raise ValueError("file root label is invalid")
        object.__setattr__(self, "path", Path(self.path).expanduser().absolute())


@dataclass(frozen=True)
class ScannedFile:
    path: str
    root_key: str
    name: str
    size_bytes: int
    extension: str
    identity: str
    mtime_ns: int
    sha256: str | None = None
    duplicate_group: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class CleanupScan:
    candidates: tuple[ScannedFile, ...]
    roots_scanned: tuple[str, ...]
    unavailable_roots: tuple[str, ...]
    inaccessible: tuple[str, ...]
    warnings: tuple[str, ...]
    complete: bool
    files_seen: int
    bytes_hashed: int


@dataclass(frozen=True)
class CleanupProposal:
    """Immutable exact proposal; its file manifest remains transient in memory."""
    request: ApprovalRequest
    presentation: ApprovalPresentation
    selection: CleanupSelection
    scan: CleanupScan
    manifest: tuple[ScannedFile, ...]


def parse_cleanup_request(text: str) -> CleanupQuery:
    """Recognize a bounded cleanup intent without accepting model-supplied paths."""
    if not isinstance(text, str):
        return CleanupQuery(False)
    normalized = " ".join(re.sub(r"[^a-z0-9:._\\/ -]+", " ", text.lower()).split())
    cues = (
        "clean up", "cleanup", "duplicate file", "duplicate files", "find duplicates",
        "identify duplicates", "cache file", "cache files", "browser cache",
        "identify cache", "find cache", "clear cache", "clear caches", "clean cache",
        "remove duplicate", "organize downloads",
    )
    if not any(cue in normalized for cue in cues):
        return CleanupQuery(False)

    # The user may choose Downloads as the one supported custom scope. Arbitrary
    # paths, Desktop/Documents, and other user-supplied locations are refused.
    mentions_downloads = bool(re.search(r"\bdownloads?\b", normalized))
    if re.search(r"(?:[a-z]:[\\/]|\\\\[^ ]+|/[^ ]+)", normalized):
        return CleanupQuery(True, refusal="I can inspect only Downloads and the specifically supported browser cache folders. I won't scan an arbitrary path.")
    for unsupported in ("desktop", "documents", "my project", "project folder", "temp folder", "temporary folder"):
        if unsupported in normalized and not (unsupported == "temp folder"):
            return CleanupQuery(True, refusal="That location is not in the supported inspection scope. I can inspect Downloads and the mapped Chrome/Edge caches.")
    download_scope = bool(
        re.search(r"\b(?:in|from|within|under)\s+(?:my\s+)?downloads\b", normalized)
        or re.search(r"\bonly\s+(?:(?:inspect|scan|clean(?:\s+up)?)\s+)?(?:my\s+)?downloads\b", normalized)
        or re.search(r"\bclean(?:\s+up)?\s+(?:my\s+)?downloads(?:\s+folder)?$", normalized)
        or normalized.startswith("organize downloads")
    )
    if mentions_downloads and not download_scope:
        return CleanupQuery(True, refusal="Please clarify whether you want the supported Downloads folder included. I won't infer a path scope.")
    mentions_duplicates = any(word in normalized for word in ("duplicate", "copies", "copy"))
    mentions_cache = any(word in normalized for word in ("cache", "cached", "browser"))
    if not mentions_duplicates and not mentions_cache:
        mentions_duplicates = mentions_cache = True
    if download_scope or (mentions_duplicates and not mentions_cache):
        roots = ("downloads",)
    elif mentions_cache and not mentions_duplicates:
        roots = ("chrome_cache", "edge_cache")
    else:
        roots = _ROOT_ORDER
    return CleanupQuery(True, CleanupSelection(
        roots=roots, include_duplicates=mentions_duplicates, include_cache=mentions_cache,
    ))


def _identity_from_stat(value: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(getattr(value, "st_dev", 0)), int(getattr(value, "st_ino", 0)),
        int(value.st_size), int(getattr(value, "st_mtime_ns", int(value.st_mtime * 1_000_000_000))),
    )


def _identity_text(value: os.stat_result) -> str:
    dev, inode, size, modified = _identity_from_stat(value)
    return f"dev={dev};ino={inode};size={size};mtime_ns={modified}"


def _is_reparse(value: os.stat_result) -> bool:
    return bool(getattr(value, "st_file_attributes", 0) & _REPARSE_POINT)


class FileCleanupInspector:
    """Inspect only injected/trusted roots using bounded traversal and hashing."""

    def __init__(
        self,
        roots: tuple[FileRoot, ...] | None = None,
        *,
        max_entries: int = _MAX_ENTRIES,
        max_manifest_items: int = _MAX_MANIFEST_ITEMS,
        max_hash_file_bytes: int = _MAX_HASH_FILE_BYTES,
        max_hash_bytes: int = _MAX_HASH_BYTES,
    ):
        self.roots = roots if roots is not None else self.trusted_roots()
        if any(root.key not in _ROOT_ORDER for root in self.roots):
            raise ValueError("inspector roots must use allow-listed trusted root IDs")
        limits = (max_entries, max_manifest_items, max_hash_file_bytes, max_hash_bytes)
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in limits):
            raise ValueError("inspection limits must be positive")
        self.max_entries = max_entries
        self.max_manifest_items = max_manifest_items
        self.max_hash_file_bytes = max_hash_file_bytes
        self.max_hash_bytes = max_hash_bytes

    @staticmethod
    def trusted_roots() -> tuple[FileRoot, ...]:
        roots = [FileRoot("downloads", _ROOT_LABELS["downloads"], Path.home() / "Downloads")]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            base = Path(local)
            roots.extend((
                FileRoot("chrome_cache", _ROOT_LABELS["chrome_cache"],
                         base / "Google" / "Chrome" / "User Data" / "Default" / "Cache" / "Cache_Data"),
                FileRoot("edge_cache", _ROOT_LABELS["edge_cache"],
                         base / "Microsoft" / "Edge" / "User Data" / "Default" / "Cache" / "Cache_Data"),
            ))
        return tuple(roots)

    def inspect(self, selection: CleanupSelection) -> CleanupScan:
        root_keys = []
        if selection.include_duplicates and "downloads" in selection.roots:
            root_keys.append("downloads")
        if selection.include_cache:
            root_keys.extend(key for key in selection.roots if key != "downloads")
        root_keys = tuple(key for key in _ROOT_ORDER if key in root_keys)
        selected_roots = tuple(root for root in self.roots if root.key in root_keys)
        unavailable: list[str] = []
        inaccessible: list[str] = []
        warnings: list[str] = []
        files: list[ScannedFile] = []
        seen_entries = 0
        complete = True

        for root_key in root_keys:
            root = next((candidate for candidate in selected_roots if candidate.key == root_key), None)
            if root is None:
                unavailable.append(f"{_ROOT_LABELS[root_key]}: no supported path is configured")
                complete = False
                continue
            try:
                root_stat = root.path.stat(follow_symlinks=False)
                if not stat.S_ISDIR(root_stat.st_mode) or _is_reparse(root_stat):
                    unavailable.append(f"{root.label}: path is absent or is not a plain directory")
                    complete = False
                    continue
            except FileNotFoundError:
                unavailable.append(f"{root.label}: directory is not present")
                complete = False
                continue
            except OSError as exc:
                inaccessible.append(f"{root.label}: {type(exc).__name__}")
                complete = False
                continue

            pending = [root.path]
            while pending:
                directory = pending.pop()
                try:
                    directory_info = directory.stat(follow_symlinks=False)
                    if not stat.S_ISDIR(directory_info.st_mode) or _is_reparse(directory_info):
                        inaccessible.append(f"{root.label}: a directory changed or became a reparse point")
                        complete = False
                        continue
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            seen_entries += 1
                            if seen_entries > self.max_entries:
                                warnings.append(f"Traversal stopped at the {self.max_entries}-entry safety limit.")
                                complete = False
                                pending.clear()
                                break
                            try:
                                # Path.stat provides stable file identity values on
                                # Windows filesystems where DirEntry.stat may
                                # expose zero device/inode fields.
                                entry_path = Path(entry.path)
                                info = entry_path.stat(follow_symlinks=False)
                                if _is_reparse(info) or entry.is_symlink():
                                    continue
                                if stat.S_ISDIR(info.st_mode):
                                    pending.append(Path(entry.path))
                                    continue
                                if not stat.S_ISREG(info.st_mode):
                                    continue
                                if len(files) >= self.max_manifest_items:
                                    warnings.append(f"Candidate collection stopped at the {self.max_manifest_items}-file safety limit.")
                                    complete = False
                                    pending.clear()
                                    break
                                files.append(ScannedFile(
                                    path=str(entry_path.absolute()),
                                    root_key=root_key,
                                    name=entry.name,
                                    size_bytes=int(info.st_size),
                                    extension=Path(entry.name).suffix.lower() or "(no extension)",
                                    identity=_identity_text(info),
                                    mtime_ns=_identity_from_stat(info)[3],
                                    reason=("File is within an explicitly mapped application cache directory."
                                            if root_key != "downloads" else ""),
                                ))
                            except OSError as exc:
                                inaccessible.append(f"{root.label}: an entry could not be inspected ({type(exc).__name__})")
                                complete = False
                except OSError as exc:
                    inaccessible.append(f"{root.label}: a directory could not be read ({type(exc).__name__})")
                    complete = False

        buckets: dict[int, list[ScannedFile]] = {}
        if selection.include_duplicates:
            for candidate in files:
                if candidate.root_key == "downloads":
                    buckets.setdefault(candidate.size_bytes, []).append(candidate)
        hashed: dict[str, ScannedFile] = {}
        bytes_hashed = 0
        for size, bucket in buckets.items():
            if len(bucket) < 2:
                continue
            if size > self.max_hash_file_bytes:
                warnings.append("Some same-size files exceeded the per-file hashing safety limit; they were not called duplicates.")
                complete = False
                continue
            if bytes_hashed + (size * len(bucket)) > self.max_hash_bytes:
                warnings.append("Hashing stopped at the total byte safety limit; unverified files were not called duplicates.")
                complete = False
                continue
            for candidate in bucket:
                try:
                    digest = self._hash_stable_file(Path(candidate.path), candidate)
                    if digest is None:
                        inaccessible.append(f"{_ROOT_LABELS[candidate.root_key]}: a file changed or became unreadable during comparison")
                        complete = False
                        continue
                    bytes_hashed += size
                    hashed[candidate.path] = ScannedFile(
                        **{**candidate.__dict__, "sha256": digest}
                    )
                except OSError as exc:
                    inaccessible.append(f"{_ROOT_LABELS[candidate.root_key]}: a file could not be hashed ({type(exc).__name__})")
                    complete = False

        hash_groups: dict[str, list[ScannedFile]] = {}
        for candidate in hashed.values():
            hash_groups.setdefault(candidate.sha256 or "", []).append(candidate)
        duplicates: dict[str, ScannedFile] = {}
        for digest, group in hash_groups.items():
            if len(group) < 2:
                continue
            # Keep one deterministic original. Only additional, content-matched
            # copies enter the proposed manifest.
            ordered = sorted(group, key=lambda item: (item.path.casefold(), item.path))
            group_id = hashlib.sha256((str(ordered[0].size_bytes) + digest).encode("ascii")).hexdigest()[:16]
            for copy in ordered[1:]:
                duplicates[copy.path] = ScannedFile(
                    **{**copy.__dict__, "duplicate_group": group_id,
                      "reason": "Content matches a separately retained file (SHA-256 and size verified)."}
                )

        cache_files: dict[str, ScannedFile] = {}
        if selection.include_cache:
            for item in files:
                if item.root_key == "downloads":
                    continue
                if not self._file_unchanged(item):
                    inaccessible.append(f"{_ROOT_LABELS[item.root_key]}: a cache file changed or became unreadable during inspection")
                    complete = False
                    continue
                cache_files[item.path] = item
        duplicate_files = duplicates if selection.include_duplicates else {}
        final: list[ScannedFile] = []
        for path in sorted(set(cache_files) | set(duplicate_files), key=lambda item: (item.casefold(), item)):
            cached = cache_files.get(path)
            duplicate = duplicate_files.get(path)
            selected = duplicate or cached
            reason_parts = []
            if cached:
                reason_parts.append(cached.reason)
            if duplicate:
                reason_parts.append(duplicate.reason)
            final.append(ScannedFile(
                **{**selected.__dict__, "reason": " ".join(reason_parts)}
            ))
        return CleanupScan(
            tuple(final), root_keys, tuple(unavailable), tuple(inaccessible),
            tuple(dict.fromkeys(warnings)), complete, len(files), bytes_hashed,
        )

    def _hash_stable_file(self, path: Path, candidate: ScannedFile) -> str | None:
        before_path = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(before_path.st_mode) or _is_reparse(before_path):
            return None
        if _identity_text(before_path) != candidate.identity:
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                before_fd = os.fstat(descriptor)
                if _identity_from_stat(before_fd) != _identity_from_stat(before_path):
                    return None
                hasher = hashlib.sha256()
                while True:
                    chunk = stream.read(_HASH_CHUNK_BYTES)
                    if not chunk:
                        break
                    hasher.update(chunk)
                after_fd = os.fstat(descriptor)
            after_path = path.stat(follow_symlinks=False)
            identity = _identity_from_stat(before_path)
            if any(_identity_from_stat(value) != identity for value in (before_fd, after_fd, after_path)):
                return None
            if _is_reparse(after_path):
                return None
            return hasher.hexdigest()
        finally:
            os.close(descriptor)

    @staticmethod
    def _file_unchanged(candidate: ScannedFile) -> bool:
        try:
            current = Path(candidate.path).stat(follow_symlinks=False)
        except OSError:
            return False
        return (
            stat.S_ISREG(current.st_mode)
            and not _is_reparse(current)
            and _identity_text(current) == candidate.identity
        )


def _describe_scan(scan: CleanupScan, selection: CleanupSelection) -> str:
    lines = [
        "This read-only inspection is bounded to these supported locations: "
        + (", ".join(_ROOT_LABELS[key] for key in scan.roots_scanned) or "no readable locations") + ".",
        f"Verified manifest items: {len(scan.candidates)}. Files inspected: {scan.files_seen}. "
        f"Bytes read for duplicate hashing: {scan.bytes_hashed}.",
        "Duplicate comparison is limited to Downloads. Candidates require equal file size and SHA-256 content; one deterministic copy is retained.",
        "Cache candidates are classified only by their location inside the explicitly mapped Chrome or Edge cache directory.",
        "No file was changed. The proposed future operation is a move to the Windows Recycle Bin; this phase does not execute it.",
    ]
    if scan.unavailable_roots:
        lines.append("Unsupported or unavailable locations: " + "; ".join(scan.unavailable_roots))
    if scan.inaccessible:
        lines.append("Inaccessible or changing entries were excluded: " + "; ".join(scan.inaccessible[:30]))
        if len(scan.inaccessible) > 30:
            lines.append(f"Additional inaccessible entries: {len(scan.inaccessible) - 30}.")
    if scan.warnings:
        lines.append("Coverage limits: " + "; ".join(scan.warnings))
    return "\n".join(lines)


class FileCleanupProposalBuilder:
    """Convert trusted inspection output into a durable exact approval request."""

    def __init__(
        self,
        store,
        application_session_id: str,
        *,
        inspector: FileCleanupInspector | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.store = store
        if not isinstance(application_session_id, str) or not application_session_id or len(application_session_id) > 64:
            raise ValueError("application session ID is invalid")
        self.application_session_id = application_session_id
        self.inspector = inspector or FileCleanupInspector()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._tasks: dict[str, tuple[TaskLifecycleAdapter, datetime]] = {}
        self._proposals: dict[str, CleanupProposal] = {}
        self._revision_counts: dict[str, int] = {}

    def create_for_utterance(self, text: str) -> CleanupProposal:
        query = parse_cleanup_request(text)
        if not query.matched:
            raise CleanupRequestError("no supported cleanup intent was found")
        if query.refusal:
            raise CleanupRequestError(query.refusal)
        return self._create(query.selection)

    def revise(
        self, request: ApprovalRequest, presentation: ApprovalPresentation, text: str,
    ) -> tuple[ApprovalRequest, ApprovalPresentation]:
        with self._lock:
            current = self._proposals.get(request.request_id)
        if current is None or not presentation.is_bound_to(request):
            raise ProposalClarificationRequired("This proposal is no longer available for safe revision. Please start a new cleanup request.")
        with self._lock:
            revisions = self._revision_counts.get(request.task_id, 0)
        if revisions >= 10:
            raise ProposalClarificationRequired("This proposal has reached its safe revision limit. Please start a new cleanup request.")
        selection = self._revision_selection(current.selection, text)
        proposal = self._create(selection, existing=current)
        with self._lock:
            self._revision_counts[request.task_id] = revisions + 1
        return proposal.request, proposal.presentation

    @staticmethod
    def _revision_selection(current: CleanupSelection, text: str) -> CleanupSelection:
        normalized = " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())
        if normalized in {"show only the duplicate files", "show only duplicate files", "only duplicate files", "show duplicates only"}:
            return CleanupSelection(("downloads",), include_duplicates=True, include_cache=False)
        if normalized in {"leave the cache files", "leave cache files", "keep the cache files", "keep cache files"}:
            if not current.include_duplicates:
                raise ProposalClarificationRequired("There are no duplicate candidates in this proposal to leave while retaining cache items. Please say what should be included.")
            return CleanupSelection(("downloads",), include_duplicates=True, include_cache=False)
        if normalized in {"only inspect downloads", "only scan downloads", "inspect downloads only", "only downloads"}:
            return CleanupSelection(("downloads",), current.include_duplicates, current.include_cache)
        if normalized in {
            "move the duplicates to recycle bin", "move duplicates to recycle bin",
            "move duplicate files to recycle bin", "move duplicates to the recycle bin",
        }:
            return CleanupSelection(("downloads",), include_duplicates=True, include_cache=False)
        raise ProposalClarificationRequired("I can revise this to duplicates only, leave cache files out, inspect Downloads only, or keep duplicates as the proposed Recycle Bin items. Which do you want?")

    def _create(self, selection: CleanupSelection, *, existing: CleanupProposal | None = None) -> CleanupProposal:
        scan = self.inspector.inspect(selection)
        if not scan.candidates:
            absent = "; ".join(scan.unavailable_roots)
            coverage = f" Supported locations not available: {absent}." if absent else ""
            raise ProposalClarificationRequired(
                "I found no verified candidates for that scope. No approval request was created. "
                "You can choose another supported scope or say no." + coverage
            )
        initial_task = None
        if existing is None:
            task_id = str(uuid4())
            execution_id = str(uuid4())
            authorization_ref = f"cleanup-proposal:{uuid4().hex}"
            initial_task = TaskRecord.create(
                task_id=task_id,
                execution_location=ExecutionLocation.DEVICE_BOUND,
                owner_id="local-device",
                fencing_token=uuid4().int & ((1 << 63) - 1),
                authorization_ref=authorization_ref,
                steps=(TaskStep(
                    "1", RECYCLE_BIN_OPERATION,
                    action_classification=ActionClassification.REVERSIBLE,
                    idempotent=False,
                ),),
            )
        else:
            task_id = existing.request.task_id
            execution_id = existing.request.execution_id
            with self._lock:
                task_entry = self._tasks.get(task_id)
            if task_entry is None or task_entry[0].task.lifecycle_state != TaskState.RUNNING:
                raise ProposalClarificationRequired("The task can no longer be revised safely. Please start a new cleanup request.")

        now = self.clock().astimezone(timezone.utc)
        action_id = f"cleanup-{uuid4().hex}"
        manifest_payload = [
            {
                "path": item.path, "identity": item.identity, "size_bytes": item.size_bytes,
                "extension": item.extension, "root": item.root_key, "sha256": item.sha256,
                "duplicate_group": item.duplicate_group, "reason": item.reason,
                "operation": RECYCLE_BIN_OPERATION, "destination": "Windows Recycle Bin",
            }
            for item in scan.candidates
        ]
        arguments = {"selection": {
            "roots": list(selection.roots),
            "include_duplicates": selection.include_duplicates,
            "include_cache": selection.include_cache,
        }, "manifest": manifest_payload}
        target = {
            "destination": "Windows Recycle Bin",
            "manifest": manifest_payload,
            "retained_duplicate_copy_policy": "keep-one-deterministic-copy",
        }
        request_digest, target_digest = ApprovalRequest.digest(
            task_id=task_id, step_id="1", execution_id=execution_id, action_id=action_id,
            operation=RECYCLE_BIN_OPERATION, classification=ActionClassification.REVERSIBLE,
            arguments=arguments, target=target, policy_version=POLICY_VERSION,
        )
        request = ApprovalRequest(
            request_id=str(uuid4()), task_id=task_id, step_id="1", execution_id=execution_id,
            action_id=action_id, operation=RECYCLE_BIN_OPERATION,
            classification=ActionClassification.REVERSIBLE,
            request_digest=request_digest, target_digest=target_digest,
            policy_version=POLICY_VERSION, application_session_id=self.application_session_id,
            created_at=now, expires_at=now + timedelta(minutes=5), state=ApprovalState.PENDING,
        )
        items = tuple(ApprovalInspectionItem(
            filename=item.name,
            full_path=item.path,
            size_bytes=item.size_bytes,
            file_type=item.extension,
            proposed_operation="Move to Recycle Bin (not executed in this phase)",
            reason=item.reason,
            reversible=True,
            destination="Windows Recycle Bin",
            duplicate_group=item.duplicate_group,
            content_hash=item.sha256,
            hash_comparison=("SHA-256 and size confirmed" if item.sha256 else "not used for the trusted cache-location classification"),
            file_identity=item.identity,
            verified=True,
        ) for item in scan.candidates)
        count = len(items)
        presentation = ApprovalPresentation(
            operation_description=f"review {count} exact file candidate{'s' if count != 1 else ''} for a future Recycle Bin move",
            target_description="; ".join(dict.fromkeys(_ROOT_LABELS[item.root_key] for item in scan.candidates)),
            impact_summary=(f"The proposal contains exactly {count} verified file path{'s' if count != 1 else ''}. "
                            "No files will be changed in this phase."),
            reversible=True,
            information_leaves_device=False,
            detail_text=_describe_scan(scan, selection),
            inspection_items=items,
            inspection_complete=True,
            coverage_complete=scan.complete,
            requires_complete_inspection=True,
        ).bind_to(request)
        proposal = CleanupProposal(request, presentation, selection, scan, scan.candidates)
        if initial_task is not None:
            adapter = TaskLifecycleAdapter(initial_task, store=self.store, execution_id=execution_id)
            for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                          ExecutionPhase.EXECUTION_STARTED):
                adapter.on_execution_signal(ExecutionSignal(
                    phase, execution_id=execution_id, task_id=task_id,
                ))
            started_at = self.clock()
            with self._lock:
                self._tasks[task_id] = (adapter, started_at)
        with self._lock:
            self._proposals[request.request_id] = proposal
        return proposal

    def on_terminal(self, request: ApprovalRequest) -> None:
        """Close the proposal's tracked attempt without claiming any file effect."""
        with self._lock:
            task_entry = self._tasks.get(request.task_id)
        if task_entry is None:
            return
        adapter, started_at = task_entry
        status = ExecutionStatus.REJECTED if request.state == ApprovalState.DENIED else ExecutionStatus.UNKNOWN
        summary = (
            "The user denied the proposal; no file operation was dispatched."
            if status == ExecutionStatus.REJECTED
            else "The approval decision was recorded, but Stage C action dispatch is not implemented. No file operation was dispatched."
        )
        now = max(self.clock(), started_at)
        outcome = ExecutionOutcome(
            status=status, summary=summary,
            steps=(StepExecutionOutcome(
                "step_1", RECYCLE_BIN_OPERATION, StepExecutionStatus.SKIPPED, 0, None,
                failure_code="stage_c_not_implemented" if status == ExecutionStatus.UNKNOWN else "user_denied",
                duration_seconds=0.0,
            ),),
            verification_status=VerificationStatus.UNKNOWN if status == ExecutionStatus.UNKNOWN else VerificationStatus.NOT_RUN,
            plan_validated=True, execution_started=True, execution_stopped=True,
            cancellation_requested=False, failure_code="stage_c_not_implemented" if status == ExecutionStatus.UNKNOWN else "user_denied",
            started_at=started_at, finished_at=now,
            duration_seconds=max(0.0, (now - started_at).total_seconds()),
            execution_id=request.execution_id, task_id=request.task_id,
        )
        adapter.on_execution_signal(ExecutionSignal(
            ExecutionPhase.EXECUTION_FINISHED, outcome,
            execution_id=request.execution_id, task_id=request.task_id,
        ))
        with self._lock:
            self._tasks.pop(request.task_id, None)
            self._revision_counts.pop(request.task_id, None)
            self._proposals = {
                request_id: proposal for request_id, proposal in self._proposals.items()
                if proposal.request.task_id != request.task_id
            }

    def on_start_failed(self, request: ApprovalRequest) -> None:
        """Close a tracked proposal attempt when it could not enter the coordinator."""
        from dataclasses import replace
        self.on_terminal(replace(request, state=ApprovalState.CANCELLED))

