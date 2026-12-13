"""Transactional, content-minimal local persistence for MK37 task state.

The store persists validated task contracts and recovery metadata only. It does
not persist prompts, transcripts, tool arguments/results, or artifact contents.
SQLite is local-only; fencing tokens are stored as metadata and are not
distributed enforcement.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Mapping, Protocol
from uuid import UUID

from core.execution_outcome import (
    ExecutionOutcome,
    ExecutionStatus,
    StepExecutionStatus,
    VerificationStatus,
)
from core.task_contract import (
    ActionClassification,
    ArtifactRef,
    ExternalActionCondition,
    SideEffectStatus,
    TaskRecord,
    TaskState,
    TaskVersionConflict,
)

log = logging.getLogger(__name__)

SCHEMA_VERSION = 3
_SAFE_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_OPAQUE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@+-]{0,255}$")
_MEDIA_TYPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]{0,63}/[A-Za-z0-9][A-Za-z0-9.+-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_SENSITIVE_MARKER = re.compile(r"api[_-]?key|secret|password|credential|bearer|access[_-]?token", re.IGNORECASE)
_TRACKING_STATES = {"TRACKED"}
_VERIFY_STATES = {item.value for item in VerificationStatus}
_UNRESOLVED_STATES = {
    TaskState.CREATED.value, TaskState.VALIDATING.value, TaskState.READY.value,
    TaskState.RUNNING.value, TaskState.PAUSE_REQUESTED.value, TaskState.CHECKPOINTING.value,
    TaskState.CHECKPOINTED.value, TaskState.HANDOFF_PENDING.value, TaskState.VERIFYING.value,
    TaskState.RECONCILIATION_REQUIRED.value, TaskState.NEEDS_USER.value,
}


class TaskStoreError(RuntimeError):
    """Base error for task persistence failures."""


class TaskStoreCorruptionError(TaskStoreError):
    """Database is corrupt or has inconsistent persisted task state."""


class UnsupportedSchemaVersion(TaskStoreError):
    """Database schema is newer than this Jarvis build supports."""


class DuplicateTaskError(TaskStoreError):
    """A task ID already exists with different durable content."""


class TaskNotFoundError(TaskStoreError):
    """Requested durable task does not exist."""


class SafeFailureCategory(str):
    """Allow-listed failure labels; arbitrary exception text is never stored."""

    NONE = "NONE"
    VALIDATION = "VALIDATION"
    EXECUTION = "EXECUTION"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"
    TIMEOUT = "TIMEOUT"
    PROVIDER = "PROVIDER"
    STORAGE = "STORAGE"

    @classmethod
    def from_code(cls, code: str | None, status: str | None = None) -> str:
        if code is not None and not isinstance(code, str):
            return cls.UNKNOWN
        if not code:
            if status == ExecutionStatus.SUCCEEDED.value:
                return cls.NONE
            return cls.UNKNOWN
        if code in {"plan_rejected", "empty_plan"}:
            return cls.VALIDATION
        if code in {"execution_cancelled", "cancelled_before_start"}:
            return cls.CANCELLED
        if code in {"timeout", "tool_timeout"}:
            return cls.TIMEOUT
        if code in {"provider_error", "provider_unavailable"}:
            return cls.PROVIDER
        if code in {"executor_error", "step_execution_failed"}:
            return cls.EXECUTION
        if code in {"storage_error", "persistence_error"}:
            return cls.STORAGE
        return cls.UNKNOWN


class ExecutionAttemptStatus(str, Enum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


def _require_code(value: str, name: str) -> str:
    if not isinstance(value, str) or not _SAFE_CODE.fullmatch(value) or _SENSITIVE_MARKER.search(value):
        raise ValueError(f"{name} must be a short opaque identifier")
    return value


def _require_opaque_ref(value: str, name: str) -> str:
    if (not isinstance(value, str) or not _OPAQUE_REF.fullmatch(value)
            or ".." in value or "\\" in value or _SENSITIVE_MARKER.search(value)
            or re.match(r"^[A-Za-z]:/", value) or value.lower().startswith("file:")):
        raise ValueError(f"{name} must be an opaque reference, not a local path")
    return value


def _require_uuid(value: str, name: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"{name} must be a UUID") from exc


def _utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value, "timestamp").isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    try:
        return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")), "timestamp")
    except (ValueError, AttributeError) as exc:
        raise TaskStoreCorruptionError("stored timestamp is invalid") from exc


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _duration(value: int | float | None, name: str) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return value


@dataclass(frozen=True)
class StoredTask:
    task: TaskRecord
    tracking_status: str = "TRACKED"
    verification_status: VerificationStatus = VerificationStatus.UNKNOWN

    def __post_init__(self) -> None:
        if not isinstance(self.task, TaskRecord):
            raise ValueError("stored task must contain a validated TaskRecord")
        if self.tracking_status not in _TRACKING_STATES:
            raise ValueError("invalid persisted tracking status")
        if not isinstance(self.verification_status, VerificationStatus):
            object.__setattr__(self, "verification_status", VerificationStatus(self.verification_status))


@dataclass(frozen=True)
class ExecutionAttemptRecord:
    execution_id: str
    task_id: str
    attempt_id: str
    started_at: datetime
    ended_at: datetime | None
    status: ExecutionAttemptStatus
    verification_status: VerificationStatus
    failure_category: str = SafeFailureCategory.NONE
    duration_seconds: float | None = None

    def __post_init__(self) -> None:
        for name in ("execution_id", "task_id", "attempt_id"):
            object.__setattr__(self, name, _require_uuid(getattr(self, name), name))
        object.__setattr__(self, "started_at", _utc(self.started_at, "started_at"))
        if self.ended_at is not None:
            object.__setattr__(self, "ended_at", _utc(self.ended_at, "ended_at"))
            if self.ended_at < self.started_at:
                raise ValueError("ended_at cannot precede started_at")
        if not isinstance(self.status, ExecutionAttemptStatus):
            object.__setattr__(self, "status", ExecutionAttemptStatus(self.status))
        if not isinstance(self.verification_status, VerificationStatus):
            object.__setattr__(self, "verification_status", VerificationStatus(self.verification_status))
        if self.failure_category not in {
            SafeFailureCategory.NONE, SafeFailureCategory.VALIDATION, SafeFailureCategory.EXECUTION,
            SafeFailureCategory.CANCELLED, SafeFailureCategory.UNKNOWN, SafeFailureCategory.TIMEOUT,
            SafeFailureCategory.PROVIDER, SafeFailureCategory.STORAGE,
        }:
            raise ValueError("invalid safe failure category")
        object.__setattr__(self, "duration_seconds", _duration(self.duration_seconds, "duration_seconds"))


@dataclass(frozen=True)
class StepRecord:
    execution_id: str
    task_id: str
    step_id: str
    operation: str
    status: StepExecutionStatus
    attempt_count: int
    started_at: datetime | None
    ended_at: datetime | None
    verification_status: VerificationStatus
    failure_category: str = SafeFailureCategory.NONE
    duration_seconds: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "execution_id", _require_uuid(self.execution_id, "execution_id"))
        object.__setattr__(self, "task_id", _require_uuid(self.task_id, "task_id"))
        _require_code(self.step_id, "step_id")
        _require_code(self.operation, "operation")
        if not isinstance(self.status, StepExecutionStatus):
            object.__setattr__(self, "status", StepExecutionStatus(self.status))
        if (isinstance(self.attempt_count, bool) or not isinstance(self.attempt_count, int)
                or self.attempt_count < 0):
            raise ValueError("attempt_count must be a non-negative integer")
        if self.started_at is not None:
            object.__setattr__(self, "started_at", _utc(self.started_at, "started_at"))
        if self.ended_at is not None:
            object.__setattr__(self, "ended_at", _utc(self.ended_at, "ended_at"))
        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValueError("ended_at cannot precede started_at")
        if not isinstance(self.verification_status, VerificationStatus):
            object.__setattr__(self, "verification_status", VerificationStatus(self.verification_status))
        if self.failure_category not in {
            SafeFailureCategory.NONE, SafeFailureCategory.VALIDATION, SafeFailureCategory.EXECUTION,
            SafeFailureCategory.CANCELLED, SafeFailureCategory.UNKNOWN, SafeFailureCategory.TIMEOUT,
            SafeFailureCategory.PROVIDER, SafeFailureCategory.STORAGE,
        }:
            raise ValueError("invalid safe failure category")
        object.__setattr__(self, "duration_seconds", _duration(self.duration_seconds, "duration_seconds"))


@dataclass(frozen=True)
class CheckpointRecord:
    checkpoint_id: str
    task_id: str
    task_version: int
    safe_boundary: str
    completed_step_refs: tuple[str, ...]
    contract_version: int
    compatibility_version: str
    artifact_manifest_refs: tuple[str, ...] = ()
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        object.__setattr__(self, "checkpoint_id", _require_code(self.checkpoint_id, "checkpoint_id"))
        object.__setattr__(self, "task_id", _require_uuid(self.task_id, "task_id"))
        if self.task_version < 0 or self.contract_version <= 0:
            raise ValueError("checkpoint versions are invalid")
        _require_code(self.safe_boundary, "safe_boundary")
        _require_code(self.compatibility_version, "compatibility_version")
        steps = tuple(_require_code(item, "completed_step_ref") for item in self.completed_step_refs)
        artifacts = tuple(_require_code(item, "artifact_manifest_ref") for item in self.artifact_manifest_refs)
        if len(set(steps)) != len(steps) or len(set(artifacts)) != len(artifacts):
            raise ValueError("checkpoint references must be unique")
        object.__setattr__(self, "completed_step_refs", steps)
        object.__setattr__(self, "artifact_manifest_refs", artifacts)
        object.__setattr__(self, "created_at", _utc(self.created_at, "created_at"))


@dataclass(frozen=True)
class ArtifactManifest:
    artifact_id: str
    task_id: str
    content_sha256: str | None
    size_bytes: int | None
    media_type: str
    storage_ref: str
    readiness_state: str
    access_policy_ref: str
    retention_metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        _require_code(self.artifact_id, "artifact_id")
        object.__setattr__(self, "task_id", _require_uuid(self.task_id, "task_id"))
        if self.content_sha256 is not None and not _SHA256.fullmatch(self.content_sha256):
            raise ValueError("content_sha256 must be a SHA-256 digest")
        if self.size_bytes is not None and (
            isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int) or self.size_bytes < 0
        ):
            raise ValueError("size_bytes must be a non-negative integer")
        if not _MEDIA_TYPE.fullmatch(self.media_type):
            raise ValueError("media_type is invalid")
        object.__setattr__(self, "storage_ref", _require_opaque_ref(self.storage_ref, "storage_ref"))
        if self.readiness_state not in {"DECLARED", "READY", "MISSING", "REVOKED"}:
            raise ValueError("invalid artifact readiness state")
        _require_code(self.access_policy_ref, "access_policy_ref")
        raw_metadata = self.retention_metadata
        if isinstance(raw_metadata, Mapping):
            normalized = tuple(sorted(raw_metadata.items()))
        else:
            normalized = tuple(sorted(tuple(item) for item in raw_metadata))
        allowed = {"retention_class", "expires_at_utc", "deletion_required"}
        if any(key not in allowed or not isinstance(value, str) or len(value) > 64 for key, value in normalized):
            raise ValueError("retention metadata contains unsupported fields")
        if len({key for key, _value in normalized}) != len(normalized):
            raise ValueError("retention metadata keys must be unique")
        for key, value in normalized:
            if key == "retention_class":
                _require_code(value, "retention_class")
            elif key == "expires_at_utc":
                _parse_iso(value)
            elif key == "deletion_required" and value not in {"true", "false"}:
                raise ValueError("deletion_required must be true or false")
        object.__setattr__(self, "retention_metadata", normalized)


@dataclass(frozen=True)
class ExternalActionRecord:
    action_id: str
    task_id: str
    step_id: str | None
    idempotency_key: str | None
    action_classification: ActionClassification
    status: SideEffectStatus
    request_digest: str | None
    result_ref: str | None
    reconciliation_status: str
    required: bool = True
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    execution_id: str | None = None
    authorization_decision: str = "UNKNOWN"
    approval_ref: str | None = None
    created_at: datetime | None = None
    reconciliation_outcome: str | None = None
    reconciled_at: datetime | None = None
    reconciliation_evidence_ref: str | None = None
    reconciled_by: str | None = None

    def __post_init__(self) -> None:
        _require_code(self.action_id, "action_id")
        object.__setattr__(self, "task_id", _require_uuid(self.task_id, "task_id"))
        if self.step_id is not None:
            _require_code(self.step_id, "step_id")
        if self.idempotency_key is not None:
            _require_code(self.idempotency_key, "idempotency_key")
        if not isinstance(self.action_classification, ActionClassification):
            object.__setattr__(self, "action_classification", ActionClassification(self.action_classification))
        if not isinstance(self.status, SideEffectStatus):
            object.__setattr__(self, "status", SideEffectStatus(self.status))
        if self.request_digest is not None and not _SHA256.fullmatch(self.request_digest):
            raise ValueError("request_digest must be a SHA-256 digest")
        if self.result_ref is not None:
            object.__setattr__(self, "result_ref", _require_opaque_ref(self.result_ref, "result_ref"))
        if self.reconciliation_status not in {"NOT_REQUIRED", "PENDING", "RECONCILED", "FAILED"}:
            raise ValueError("invalid reconciliation status")
        if self.execution_id is not None:
            object.__setattr__(self, "execution_id", _require_uuid(self.execution_id, "execution_id"))
        if self.authorization_decision not in {"AUTHORIZED", "DENIED", "UNKNOWN"}:
            raise ValueError("invalid authorization decision")
        if self.approval_ref is not None:
            object.__setattr__(self, "approval_ref", _require_opaque_ref(self.approval_ref, "approval_ref"))
        if self.reconciliation_outcome is not None and self.reconciliation_outcome not in {
            "CONFIRMED_COMPLETED", "CONFIRMED_NOT_PERFORMED",
        }:
            raise ValueError("invalid reconciliation outcome")
        if self.reconciliation_evidence_ref is not None:
            object.__setattr__(
                self, "reconciliation_evidence_ref",
                _require_opaque_ref(self.reconciliation_evidence_ref, "reconciliation_evidence_ref"),
            )
        if self.reconciled_by is not None:
            object.__setattr__(self, "reconciled_by", _require_code(self.reconciled_by, "reconciled_by"))
        if self.status.unresolved and self.reconciliation_status != "PENDING":
            raise ValueError("unresolved external actions must be marked PENDING reconciliation")
        if self.status == SideEffectStatus.RECONCILED and self.reconciliation_status != "RECONCILED":
            raise ValueError("reconciled external actions must carry RECONCILED status")
        if self.status == SideEffectStatus.FAILED and self.reconciliation_status != "FAILED":
            raise ValueError("failed external actions must carry FAILED reconciliation")
        if not isinstance(self.required, bool):
            raise ValueError("required must be boolean")
        object.__setattr__(self, "updated_at", _utc(self.updated_at, "updated_at"))
        created = self.created_at or self.updated_at
        object.__setattr__(self, "created_at", _utc(created, "created_at"))
        if self.reconciled_at is not None:
            object.__setattr__(self, "reconciled_at", _utc(self.reconciled_at, "reconciled_at"))
        if self.status == SideEffectStatus.RECONCILED:
            if (self.execution_id is not None
                    and (self.reconciliation_outcome is None or self.reconciled_at is None
                         or self.reconciliation_evidence_ref is None or self.reconciled_by is None)):
                raise ValueError("reconciled actions need an explicit outcome and decision timestamp")
        elif any(value is not None for value in (
            self.reconciliation_outcome, self.reconciled_at,
            self.reconciliation_evidence_ref, self.reconciled_by,
        )):
            raise ValueError("only reconciled actions may carry reconciliation outcome metadata")


@dataclass(frozen=True)
class ApprovalAuditRecord:
    request_id: str
    task_id: str
    step_id: str
    execution_id: str
    action_id: str
    operation: str
    classification: str
    request_digest: str
    target_digest: str
    policy_version: str
    application_session_id: str
    state: str
    decision_source: str | None
    created_at: datetime
    expires_at: datetime
    decision_at: datetime | None = None
    consumed_at: datetime | None = None
    revoked_at: datetime | None = None
    revocation_reason: str | None = None
    supersedes_request_id: str | None = None
    interaction_ref: str | None = None

    def __post_init__(self):
        for name in ("request_id", "task_id", "execution_id"):
            object.__setattr__(self, name, _require_uuid(getattr(self, name), name))
        for name in ("step_id", "action_id", "operation", "policy_version", "application_session_id"):
            object.__setattr__(self, name, _require_code(getattr(self, name), name))
        for name in ("request_digest", "target_digest"):
            if not _SHA256.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be a SHA-256 digest")
        if self.state not in {"PENDING", "APPROVED", "DENIED", "EXPIRED", "REVOKED", "CANCELLED", "CONSUMED", "SUPERSEDED"}:
            raise ValueError("invalid approval state")
        for name in ("created_at", "expires_at", "decision_at", "consumed_at", "revoked_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _utc(value, name))
        if self.supersedes_request_id:
            object.__setattr__(self, "supersedes_request_id", _require_uuid(self.supersedes_request_id, "supersedes_request_id"))
        if self.interaction_ref is not None:
            object.__setattr__(self, "interaction_ref", _require_code(self.interaction_ref, "interaction_ref"))


class TaskStore(Protocol):
    """Backend-neutral interface used by lifecycle orchestration."""

    def create_task(self, task: TaskRecord) -> TaskRecord: ...
    def get_task(self, task_id: str) -> TaskRecord: ...
    def get_stored_task(self, task_id: str) -> StoredTask: ...
    def get_task_tracking_status(self, task_id: str) -> str: ...
    def update_task(self, task: TaskRecord, *, expected_version: int) -> TaskRecord: ...
    def begin_execution(
        self, task: TaskRecord, *, expected_version: int, execution_id: str,
        attempt_id: str, started_at: datetime,
    ) -> TaskRecord: ...
    def finish_execution(
        self, task: TaskRecord, *, expected_version: int, outcome: ExecutionOutcome,
        attempt_id: str,
    ) -> TaskRecord: ...
    def list_execution_attempts(self, task_id: str) -> tuple[ExecutionAttemptRecord, ...]: ...
    def list_step_records(self, execution_id: str) -> tuple[StepRecord, ...]: ...
    def list_incomplete_tasks(self) -> tuple[TaskRecord, ...]: ...
    def get_task_verification_status(self, task_id: str) -> VerificationStatus: ...
    def record_artifact_manifest(self, manifest: ArtifactManifest) -> ArtifactManifest: ...
    def get_artifact_manifest(self, artifact_id: str) -> ArtifactManifest: ...
    def publish_checkpoint(self, task_id: str, *, expected_version: int, checkpoint: CheckpointRecord) -> TaskRecord: ...
    def get_latest_checkpoint(self, task_id: str) -> CheckpointRecord | None: ...
    def record_external_action(self, action: ExternalActionRecord, *, expected_version: int) -> TaskRecord: ...
    def list_external_actions(self, task_id: str) -> tuple[ExternalActionRecord, ...]: ...
    def get_external_action(self, task_id: str, action_id: str) -> ExternalActionRecord | None: ...
    def get_external_action_by_idempotency_key(
        self, task_id: str, idempotency_key: str,
    ) -> ExternalActionRecord | None: ...
    def create_approval_request(self, request: ApprovalAuditRecord) -> ApprovalAuditRecord: ...
    def get_approval_request(self, request_id: str) -> ApprovalAuditRecord | None: ...
    def list_approval_history(self, task_id: str) -> tuple[ApprovalAuditRecord, ...]: ...
    def transition_approval(self, request_id: str, state: str, *, at: datetime, source: str | None = None,
                            reason: str | None = None, supersedes_request_id: str | None = None) -> ApprovalAuditRecord: ...
    def consume_approval_and_prepare_action(self, request: ApprovalAuditRecord, action: ExternalActionRecord,
                                            *, now: datetime, expected_task_version: int,
                                            active_session_id: str) -> TaskRecord: ...


class SQLiteTaskStore:
    """Thread-safe local SQLite store; each operation owns a short connection."""

    def __init__(self, path: str | os.PathLike[str], *, timeout_seconds: float = 5.0):
        raw_path = os.fspath(path)
        if raw_path == ":memory:" or raw_path.startswith("file:"):
            raise ValueError("task store requires a durable local filesystem path")
        self.path = Path(raw_path).expanduser().resolve()
        if os.name == "nt" and str(self.path).startswith("\\\\"):
            raise ValueError("task store must not use a Windows network share")
        if os.name == "nt":
            try:
                import ctypes
                drive_type = ctypes.windll.kernel32.GetDriveTypeW(str(self.path.anchor))
            except (AttributeError, OSError) as exc:
                raise ValueError("cannot verify that the task store is on a local drive") from exc
            if drive_type == 4:  # DRIVE_REMOTE
                raise ValueError("task store must not use a mapped network drive")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = float(timeout_seconds)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.path), timeout=self.timeout_seconds, isolation_level=None,
        )
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(f"PRAGMA busy_timeout = {int(self.timeout_seconds * 1000)}")
            conn.execute("PRAGMA synchronous = FULL")
            return conn
        except Exception:
            conn.close()
            raise

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception as exc:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            if isinstance(exc, (TaskStoreError, TaskVersionConflict, ValueError)):
                raise
            if isinstance(exc, sqlite3.Error):
                raise TaskStoreError("SQLite transaction failed") from exc
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        try:
            conn = self._connect()
            try:
                quick_check = conn.execute("PRAGMA quick_check").fetchone()[0]
                if quick_check != "ok":
                    raise TaskStoreCorruptionError("SQLite integrity check failed")
                current = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if current > SCHEMA_VERSION:
                    raise UnsupportedSchemaVersion(
                        f"database schema {current} is newer than supported schema {SCHEMA_VERSION}"
                    )
                if current == 0:
                    existing = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                    if existing:
                        raise TaskStoreCorruptionError("unversioned task database contains unknown tables")
                    conn.execute("PRAGMA journal_mode = WAL")
                    self._create_schema_v2(conn)
                elif current == 1:
                    self._migrate_schema_v1_to_v2(conn)
                    self._migrate_schema_v2_to_v3(conn)
                elif current == 2:
                    self._migrate_schema_v2_to_v3(conn)
                self._validate_schema(conn)
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except sqlite3.DatabaseError as exc:
            raise TaskStoreCorruptionError("task database is corrupt or unreadable") from exc
        except OSError as exc:
            raise TaskStoreError("task database cannot be opened") from exc

    @staticmethod
    def _create_schema_v2(conn: sqlite3.Connection) -> None:
        conn.executescript(f"""
            BEGIN IMMEDIATE;
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY,
                version INTEGER NOT NULL CHECK(version >= 0),
                lifecycle_state TEXT NOT NULL,
                execution_location TEXT NOT NULL,
                owner_id TEXT,
                fencing_token INTEGER NOT NULL CHECK(fencing_token >= 0),
                parent_task_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                progress_completed INTEGER NOT NULL CHECK(progress_completed >= 0),
                progress_total INTEGER NOT NULL CHECK(progress_total >= progress_completed),
                cancellation_requested INTEGER NOT NULL CHECK(cancellation_requested IN (0,1)),
                verification_status TEXT NOT NULL,
                tracking_status TEXT NOT NULL CHECK(tracking_status = 'TRACKED'),
                record_json TEXT NOT NULL,
                FOREIGN KEY(parent_task_id) REFERENCES tasks(task_id) DEFERRABLE INITIALLY DEFERRED
            );
            CREATE INDEX tasks_state_updated ON tasks(lifecycle_state, updated_at);
            CREATE TABLE task_relations (
                source_task_id TEXT NOT NULL,
                target_task_id TEXT NOT NULL,
                relation_type TEXT NOT NULL CHECK(relation_type IN ('PARENT_CHILD','DEPENDENCY')),
                PRIMARY KEY(source_task_id, target_task_id, relation_type),
                CHECK(source_task_id <> target_task_id),
                FOREIGN KEY(source_task_id) REFERENCES tasks(task_id) DEFERRABLE INITIALLY DEFERRED,
                FOREIGN KEY(target_task_id) REFERENCES tasks(task_id) DEFERRABLE INITIALLY DEFERRED
            );
            CREATE TABLE task_steps (
                task_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                operation TEXT NOT NULL,
                PRIMARY KEY(task_id, step_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE execution_attempts (
                execution_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                attempt_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                status TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                failure_category TEXT NOT NULL,
                duration_seconds REAL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE INDEX executions_by_task ON execution_attempts(task_id, started_at);
            CREATE TABLE step_records (
                execution_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                operation TEXT NOT NULL,
                status TEXT NOT NULL,
                attempt_count INTEGER NOT NULL CHECK(attempt_count >= 0),
                started_at TEXT,
                ended_at TEXT,
                verification_status TEXT NOT NULL,
                failure_category TEXT NOT NULL,
                duration_seconds REAL,
                PRIMARY KEY(execution_id, step_id),
                FOREIGN KEY(execution_id) REFERENCES execution_attempts(execution_id) ON DELETE CASCADE,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE artifact_manifests (
                artifact_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                content_sha256 TEXT,
                size_bytes INTEGER,
                media_type TEXT NOT NULL,
                storage_ref TEXT NOT NULL,
                readiness_state TEXT NOT NULL,
                access_policy_ref TEXT NOT NULL,
                retention_json TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE checkpoints (
                checkpoint_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                task_version INTEGER NOT NULL CHECK(task_version >= 0),
                safe_boundary TEXT NOT NULL,
                completed_step_refs_json TEXT NOT NULL,
                contract_version INTEGER NOT NULL,
                compatibility_version TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE INDEX checkpoints_by_task ON checkpoints(task_id, created_at);
            CREATE TABLE checkpoint_artifacts (
                checkpoint_id TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                PRIMARY KEY(checkpoint_id, artifact_id),
                FOREIGN KEY(checkpoint_id) REFERENCES checkpoints(checkpoint_id) ON DELETE CASCADE,
                FOREIGN KEY(artifact_id) REFERENCES artifact_manifests(artifact_id)
            );
            CREATE TABLE external_actions (
                task_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                step_id TEXT,
                idempotency_key TEXT,
                action_classification TEXT NOT NULL,
                status TEXT NOT NULL,
                request_digest TEXT,
                result_ref TEXT,
                reconciliation_status TEXT NOT NULL,
                required INTEGER NOT NULL CHECK(required IN (0,1)),
                updated_at TEXT NOT NULL,
                execution_id TEXT,
                authorization_decision TEXT NOT NULL DEFAULT 'UNKNOWN',
                approval_ref TEXT,
                created_at TEXT NOT NULL,
                reconciliation_outcome TEXT,
                reconciled_at TEXT,
                reconciliation_evidence_ref TEXT,
                reconciled_by TEXT,
                PRIMARY KEY(task_id, action_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE,
                FOREIGN KEY(task_id, step_id) REFERENCES task_steps(task_id, step_id)
            );
            CREATE UNIQUE INDEX external_action_idempotency
                ON external_actions(task_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
            CREATE TABLE IF NOT EXISTS approvals (
                request_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                execution_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                operation TEXT NOT NULL,
                classification TEXT NOT NULL,
                request_digest TEXT NOT NULL,
                target_digest TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                application_session_id TEXT NOT NULL,
                state TEXT NOT NULL,
                decision_source TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                decision_at TEXT,
                consumed_at TEXT,
                revoked_at TEXT,
                revocation_reason TEXT,
                supersedes_request_id TEXT,
                interaction_ref TEXT,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS approvals_by_task ON approvals(task_id, created_at);
            PRAGMA user_version = {SCHEMA_VERSION};
            COMMIT;
        """)

    @staticmethod
    def _migrate_schema_v1_to_v2(conn: sqlite3.Connection) -> None:
        """Add action-ledger metadata without discarding existing records."""
        conn.executescript("""
            BEGIN IMMEDIATE;
            ALTER TABLE external_actions ADD COLUMN execution_id TEXT;
            ALTER TABLE external_actions ADD COLUMN authorization_decision TEXT NOT NULL DEFAULT 'UNKNOWN';
            ALTER TABLE external_actions ADD COLUMN approval_ref TEXT;
            ALTER TABLE external_actions ADD COLUMN created_at TEXT;
            ALTER TABLE external_actions ADD COLUMN reconciliation_outcome TEXT;
            ALTER TABLE external_actions ADD COLUMN reconciled_at TEXT;
            ALTER TABLE external_actions ADD COLUMN reconciliation_evidence_ref TEXT;
            ALTER TABLE external_actions ADD COLUMN reconciled_by TEXT;
            UPDATE external_actions SET created_at = updated_at WHERE created_at IS NULL;
            PRAGMA user_version = 2;
            COMMIT;
        """)

    @staticmethod
    def _migrate_schema_v2_to_v3(conn: sqlite3.Connection) -> None:
        conn.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS approvals (
                request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, step_id TEXT NOT NULL,
                execution_id TEXT NOT NULL, action_id TEXT NOT NULL, operation TEXT NOT NULL,
                classification TEXT NOT NULL, request_digest TEXT NOT NULL, target_digest TEXT NOT NULL,
                policy_version TEXT NOT NULL, application_session_id TEXT NOT NULL, state TEXT NOT NULL,
                decision_source TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                decision_at TEXT, consumed_at TEXT, revoked_at TEXT, revocation_reason TEXT,
                supersedes_request_id TEXT,
                interaction_ref TEXT,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS approvals_by_task ON approvals(task_id, created_at);
            PRAGMA user_version = 3;
            COMMIT;
        """)

    @staticmethod
    def _validate_schema(conn: sqlite3.Connection) -> None:
        required = {
            "tasks", "task_relations", "task_steps", "execution_attempts", "step_records",
            "artifact_manifests", "checkpoints", "checkpoint_artifacts", "external_actions", "approvals",
        }
        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if not required.issubset(names):
            raise TaskStoreCorruptionError("task database schema is incomplete")
        expected = {
            "tasks": {"task_id", "version", "lifecycle_state", "record_json", "tracking_status"},
            "execution_attempts": {"execution_id", "task_id", "attempt_id", "status"},
            "step_records": {"execution_id", "step_id", "failure_category"},
            "checkpoints": {"checkpoint_id", "task_id", "task_version", "compatibility_version"},
            "artifact_manifests": {"artifact_id", "task_id", "content_sha256", "storage_ref"},
            "external_actions": {
                "task_id", "action_id", "idempotency_key", "request_digest", "execution_id",
                "authorization_decision", "approval_ref", "created_at", "reconciliation_outcome",
                "reconciled_at", "reconciliation_evidence_ref", "reconciled_by",
            },
            "approvals": {
                "request_id", "task_id", "step_id", "execution_id", "action_id", "operation",
                "classification", "request_digest", "target_digest", "policy_version",
                "application_session_id", "state", "decision_source", "created_at", "expires_at",
                "decision_at", "consumed_at", "revoked_at", "revocation_reason", "supersedes_request_id",
                "interaction_ref",
            },
        }
        for table, columns in expected.items():
            present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if not columns.issubset(present):
                raise TaskStoreCorruptionError(f"task database table {table} has incompatible columns")
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != SCHEMA_VERSION:
            raise UnsupportedSchemaVersion(f"unsupported task database schema {version}")
        if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise TaskStoreCorruptionError("task database contains broken foreign-key references")

    @staticmethod
    def _tracking_status(value: str) -> str:
        if value not in _TRACKING_STATES:
            raise ValueError("only durable TRACKED tasks can be stored")
        return value

    def _task_from_row(self, row: sqlite3.Row) -> TaskRecord:
        try:
            task = TaskRecord.from_dict(json.loads(row["record_json"]))
            self._validate_task_history(task)
            if (task.task_id != row["task_id"] or task.version != row["version"]
                    or task.lifecycle_state.value != row["lifecycle_state"]
                    or task.execution_location.value != row["execution_location"]
                    or task.owner_id != row["owner_id"] or task.fencing_token != row["fencing_token"]
                    or task.parent_task_id != row["parent_task_id"]
                    or _iso(task.created_at) != row["created_at"]
                    or _iso(task.updated_at) != row["updated_at"]
                    or task.progress.completed_steps != row["progress_completed"]
                    or task.progress.total_steps != row["progress_total"]
                    or int(task.cancellation_requested) != row["cancellation_requested"]):
                raise TaskStoreCorruptionError("task record index columns do not match validated metadata")
            if row["tracking_status"] not in _TRACKING_STATES or row["verification_status"] not in _VERIFY_STATES:
                raise TaskStoreCorruptionError("task tracking or verification metadata is invalid")
            return task
        except TaskStoreError:
            raise
        except Exception as exc:
            raise TaskStoreCorruptionError("stored task contract failed validation") from exc

    @staticmethod
    def _validate_task_history(task: TaskRecord) -> None:
        if task.version != len(task.transitions):
            raise ValueError("task version does not match lifecycle history length")
        if not task.transitions:
            if task.lifecycle_state != TaskState.CREATED:
                raise ValueError("task without lifecycle history must be CREATED")
            return
        if task.transitions[0].from_state != TaskState.CREATED:
            raise ValueError("task lifecycle history must start at CREATED")
        for previous, current in zip(task.transitions, task.transitions[1:]):
            if previous.to_state != current.from_state:
                raise ValueError("task lifecycle history contains a state discontinuity")
        for transition in task.transitions:
            if transition.kind.value != "STATE" and transition.from_state != transition.to_state:
                raise ValueError("non-state lifecycle history entry changes the task state")
        if task.transitions[-1].to_state != task.lifecycle_state:
            raise ValueError("task lifecycle state does not match its latest transition")

    def _read_task_row(self, conn: sqlite3.Connection, task_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError("task does not exist")
        return row

    @staticmethod
    def _validate_task_references(conn: sqlite3.Connection, task: TaskRecord) -> None:
        relations = conn.execute(
            "SELECT source_task_id,target_task_id,relation_type FROM task_relations "
            "WHERE source_task_id=? OR target_task_id=?", (task.task_id, task.task_id),
        ).fetchall()
        outgoing_children = {row["target_task_id"] for row in relations
                             if row["source_task_id"] == task.task_id and row["relation_type"] == "PARENT_CHILD"}
        incoming_parents = {row["source_task_id"] for row in relations
                            if row["target_task_id"] == task.task_id and row["relation_type"] == "PARENT_CHILD"}
        outgoing_dependencies = {row["target_task_id"] for row in relations
                                 if row["source_task_id"] == task.task_id and row["relation_type"] == "DEPENDENCY"}
        expected_parent = {task.parent_task_id} if task.parent_task_id else set()
        if outgoing_children != set(task.child_task_ids) or incoming_parents != expected_parent:
            raise TaskStoreCorruptionError("task parent/child relationship is inconsistent")
        if outgoing_dependencies != set(task.dependency_task_ids):
            raise TaskStoreCorruptionError("task dependency relationship is inconsistent")

        actions = conn.execute("SELECT * FROM external_actions WHERE task_id=?", (task.task_id,)).fetchall()
        stored_actions = {row["action_id"]: row for row in actions}
        if set(stored_actions) != {action.action_id for action in task.external_actions}:
            raise TaskStoreCorruptionError("task external-action metadata is inconsistent")
        for action in task.external_actions:
            row = stored_actions[action.action_id]
            if (row["status"] != action.status.value or bool(row["required"]) != action.required
                    or row["idempotency_key"] != action.idempotency_key
                    or row["action_classification"] not in {item.value for item in ActionClassification}):
                raise TaskStoreCorruptionError("task external-action state is inconsistent")

    @staticmethod
    def _task_values(task: TaskRecord, verification_status: str = VerificationStatus.UNKNOWN.value) -> tuple[Any, ...]:
        return (
            task.task_id, task.version, task.lifecycle_state.value, task.execution_location.value,
            task.owner_id, task.fencing_token, task.parent_task_id, _iso(task.created_at), _iso(task.updated_at),
            task.progress.completed_steps, task.progress.total_steps, int(task.cancellation_requested),
            verification_status, "TRACKED", _json(task.to_dict()),
        )

    def _insert_task(self, conn: sqlite3.Connection, task: TaskRecord) -> None:
        conn.execute("""INSERT INTO tasks (
            task_id,version,lifecycle_state,execution_location,owner_id,fencing_token,parent_task_id,
            created_at,updated_at,progress_completed,progress_total,cancellation_requested,
            verification_status,tracking_status,record_json
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", self._task_values(task))
        for step in task.steps:
            conn.execute("INSERT INTO task_steps(task_id,step_id,operation) VALUES (?,?,?)",
                         (task.task_id, step.step_id, step.operation))

    def _sync_relations_and_actions(self, conn: sqlite3.Connection, task: TaskRecord) -> None:
        if task.parent_task_id:
            conn.execute("INSERT OR IGNORE INTO task_relations(source_task_id,target_task_id,relation_type) VALUES (?,?,?)",
                         (task.parent_task_id, task.task_id, "PARENT_CHILD"))
        for child_id in task.child_task_ids:
            child = conn.execute("SELECT parent_task_id FROM tasks WHERE task_id=?", (child_id,)).fetchone()
            if child is not None and child["parent_task_id"] != task.task_id:
                raise ValueError("child task must record the same parent before linking")
            conn.execute("INSERT OR IGNORE INTO task_relations(source_task_id,target_task_id,relation_type) VALUES (?,?,?)",
                         (task.task_id, child_id, "PARENT_CHILD"))
        for dependency_id in task.dependency_task_ids:
            conn.execute("INSERT OR IGNORE INTO task_relations(source_task_id,target_task_id,relation_type) VALUES (?,?,?)",
                         (task.task_id, dependency_id, "DEPENDENCY"))
        for action in task.external_actions:
            reconciliation = (
                "PENDING" if action.status.unresolved else
                "RECONCILED" if action.status == SideEffectStatus.RECONCILED else
                "FAILED" if action.status == SideEffectStatus.FAILED else "NOT_REQUIRED"
            )
            conn.execute("""INSERT INTO external_actions (
                task_id,action_id,step_id,idempotency_key,action_classification,status,
                request_digest,result_ref,reconciliation_status,required,updated_at,execution_id,
                authorization_decision,approval_ref,created_at,reconciliation_outcome,reconciled_at,
                reconciliation_evidence_ref,reconciled_by
            ) VALUES (?,?,NULL,?,'EXTERNAL_SIDE_EFFECT',?,NULL,NULL,?,?,?,NULL,'UNKNOWN',NULL,?,NULL,NULL,NULL,NULL)
            ON CONFLICT(task_id,action_id) DO UPDATE SET
                idempotency_key=excluded.idempotency_key,
                status=excluded.status,
                reconciliation_status=excluded.reconciliation_status,
                required=excluded.required,
                updated_at=excluded.updated_at,created_at=excluded.created_at""",
                         (task.task_id, action.action_id, action.idempotency_key, action.status.value,
                          reconciliation, int(action.required), _iso(task.updated_at), _iso(task.updated_at)))

    def _update_task_row(
        self, conn: sqlite3.Connection, task: TaskRecord, *, expected_version: int,
        verification_status: str | None = None, allow_version_jump: bool = False,
    ) -> None:
        current = self._read_task_row(conn, task.task_id)
        if current["version"] != expected_version:
            raise TaskVersionConflict(
                f"expected task version {expected_version}, current version is {current['version']}"
            )
        version_delta = task.version - expected_version
        if (version_delta <= 0 if allow_version_jump else version_delta != 1):
            raise ValueError("updated TaskRecord has an invalid version increment")
        previous_task = self._task_from_row(current)
        if (task.transitions[:len(previous_task.transitions)] != previous_task.transitions
                or len(task.transitions) - len(previous_task.transitions) != version_delta):
            raise ValueError("updated TaskRecord does not preserve the accepted transition history")
        self._validate_task_history(task)
        next_verification = verification_status or current["verification_status"]
        if next_verification not in _VERIFY_STATES:
            raise ValueError("invalid verification state")
        values = self._task_values(task, next_verification)
        result = conn.execute("""UPDATE tasks SET
            version=?, lifecycle_state=?, execution_location=?, owner_id=?, fencing_token=?, parent_task_id=?,
            created_at=?, updated_at=?, progress_completed=?, progress_total=?, cancellation_requested=?,
            verification_status=?, record_json=?
            WHERE task_id=? AND version=?""",
                              (values[1], values[2], values[3], values[4], values[5], values[6], values[7],
                               values[8], values[9], values[10], values[11], values[12], values[14],
                               task.task_id, expected_version))
        if result.rowcount != 1:
            raise TaskVersionConflict("task version changed during update")
        self._sync_relations_and_actions(conn, task)
        for step in task.steps:
            conn.execute("INSERT OR IGNORE INTO task_steps(task_id,step_id,operation) VALUES (?,?,?)",
                         (task.task_id, step.step_id, step.operation))

    def create_task(self, task: TaskRecord) -> TaskRecord:
        if not isinstance(task, TaskRecord):
            raise TypeError("create_task requires a validated TaskRecord")
        self._validate_task_history(task)
        try:
            with self._transaction() as conn:
                existing = conn.execute("SELECT record_json FROM tasks WHERE task_id=?", (task.task_id,)).fetchone()
                serialized = _json(task.to_dict())
                if existing:
                    if existing["record_json"] == serialized:
                        return task
                    raise DuplicateTaskError("task ID already exists with different content")
                parent = None
                if task.parent_task_id:
                    parent_row = self._read_task_row(conn, task.parent_task_id)
                    parent = self._task_from_row(parent_row)
                    if task.task_id not in parent.child_task_ids:
                        parent = parent.add_child(task.task_id, expected_version=parent.version,
                                                  now=max(task.created_at, parent.updated_at))
                        self._update_task_row(conn, parent, expected_version=parent.version - 1)
                self._insert_task(conn, task)
                self._sync_relations_and_actions(conn, task)
                return task
        except TaskStoreError:
            raise
        except TaskVersionConflict:
            raise
        except ValueError:
            raise
        except sqlite3.IntegrityError as exc:
            raise TaskStoreError("task references are incomplete or inconsistent") from exc

    def get_task(self, task_id: str) -> TaskRecord:
        task_id = _require_uuid(task_id, "task_id")
        try:
            conn = self._connect()
            try:
                conn.execute("BEGIN")
                task = self._task_from_row(self._read_task_row(conn, task_id))
                self._validate_task_references(conn, task)
                conn.commit()
                return task
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except sqlite3.Error as exc:
            raise TaskStoreError("task read failed") from exc

    def get_stored_task(self, task_id: str) -> StoredTask:
        task_id = _require_uuid(task_id, "task_id")
        try:
            conn = self._connect()
            try:
                conn.execute("BEGIN")
                row = self._read_task_row(conn, task_id)
                task = self._task_from_row(row)
                self._validate_task_references(conn, task)
                conn.commit()
                return StoredTask(
                    task, row["tracking_status"], VerificationStatus(row["verification_status"]),
                )
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise TaskStoreError("stored task metadata is unavailable") from exc

    def get_task_tracking_status(self, task_id: str) -> str:
        return self.get_stored_task(task_id).tracking_status

    def update_task(self, task: TaskRecord, *, expected_version: int) -> TaskRecord:
        try:
            with self._transaction() as conn:
                self._update_task_row(conn, task, expected_version=expected_version)
            return task
        except (TaskStoreError, TaskVersionConflict, ValueError):
            raise

    def begin_execution(
        self, task: TaskRecord, *, expected_version: int, execution_id: str,
        attempt_id: str, started_at: datetime,
    ) -> TaskRecord:
        execution_id = _require_uuid(execution_id, "execution_id")
        attempt_id = _require_uuid(attempt_id, "attempt_id")
        started = _iso(started_at)
        try:
            with self._transaction() as conn:
                self._update_task_row(conn, task, expected_version=expected_version)
                existing = conn.execute("SELECT * FROM execution_attempts WHERE execution_id=?", (execution_id,)).fetchone()
                if existing:
                    if (existing["task_id"] == task.task_id and existing["attempt_id"] == attempt_id
                            and existing["started_at"] == started and existing["ended_at"] is None):
                        return task
                    raise DuplicateTaskError("execution ID already belongs to a different attempt")
                conn.execute("""INSERT INTO execution_attempts (
                    execution_id,task_id,attempt_id,started_at,ended_at,status,verification_status,
                    failure_category,duration_seconds
                ) VALUES (?,?,?,?,NULL,'RUNNING','UNKNOWN','NONE',NULL)""",
                             (execution_id, task.task_id, attempt_id, started))
            return task
        except (TaskStoreError, TaskVersionConflict, ValueError):
            raise

    def finish_execution(
        self, task: TaskRecord, *, expected_version: int, outcome: ExecutionOutcome,
        attempt_id: str,
    ) -> TaskRecord:
        if not isinstance(outcome, ExecutionOutcome):
            raise TypeError("finish_execution requires a typed ExecutionOutcome")
        if not isinstance(outcome.status, ExecutionStatus) or not isinstance(outcome.verification_status, VerificationStatus):
            raise ValueError("execution outcome status fields are invalid")
        if _utc(outcome.finished_at, "finished_at") < _utc(outcome.started_at, "started_at"):
            raise ValueError("execution outcome end precedes its start")
        execution_duration = _duration(outcome.duration_seconds, "execution duration")
        if outcome.task_id is not None and outcome.task_id != task.task_id:
            raise ValueError("execution outcome task ID does not match task record")
        execution_id = _require_uuid(outcome.execution_id, "execution_id")
        attempt_id = _require_uuid(attempt_id, "attempt_id")
        failure_category = SafeFailureCategory.from_code(outcome.failure_code, outcome.status.value)
        try:
            with self._transaction() as conn:
                self._update_task_row(
                    conn, task, expected_version=expected_version,
                    verification_status=outcome.verification_status.value,
                    allow_version_jump=True,
                )
                existing = conn.execute("SELECT * FROM execution_attempts WHERE execution_id=?", (execution_id,)).fetchone()
                if existing and (existing["task_id"] != task.task_id or existing["attempt_id"] != attempt_id):
                    raise DuplicateTaskError("execution ID already belongs to a different attempt")
                if existing and existing["ended_at"] is not None:
                    raise DuplicateTaskError("execution outcome is already finalized")
                if existing:
                    conn.execute("""UPDATE execution_attempts SET ended_at=?,status=?,verification_status=?,
                        failure_category=?,duration_seconds=? WHERE execution_id=?""",
                                 (_iso(outcome.finished_at), outcome.status.value,
                                  outcome.verification_status.value, failure_category,
                                  execution_duration, execution_id))
                else:
                    conn.execute("""INSERT INTO execution_attempts (
                        execution_id,task_id,attempt_id,started_at,ended_at,status,verification_status,
                        failure_category,duration_seconds
                    ) VALUES (?,?,?,?,?,?,?,?,?)""",
                                 (execution_id, task.task_id, attempt_id, _iso(outcome.started_at),
                                  _iso(outcome.finished_at), outcome.status.value,
                                  outcome.verification_status.value, failure_category,
                                  execution_duration))
                conn.execute("DELETE FROM step_records WHERE execution_id=?", (execution_id,))
                for step in outcome.steps:
                    if (not isinstance(step.step_id, str) or not _SAFE_CODE.fullmatch(step.step_id)
                            or not isinstance(step.operation, str) or not _SAFE_CODE.fullmatch(step.operation)):
                        raise ValueError("step metadata contains an unsafe identifier")
                    if not isinstance(step.status, StepExecutionStatus):
                        raise ValueError("step status is invalid")
                    if isinstance(step.attempts, bool) or not isinstance(step.attempts, int) or step.attempts < 0:
                        raise ValueError("step attempt count is invalid")
                    if step.verification_passed not in (True, False, None):
                        raise ValueError("step verification flag is invalid")
                    duration = _duration(step.duration_seconds, "step duration")
                    ended = outcome.finished_at if duration is not None else None
                    started = None
                    if duration is not None:
                        started = datetime.fromtimestamp(
                            max(outcome.started_at.timestamp(), outcome.finished_at.timestamp() - duration),
                            tz=timezone.utc,
                        )
                    step_verification = (
                        VerificationStatus.PASSED if step.verification_passed is True else
                        VerificationStatus.FAILED if step.verification_passed is False else
                        VerificationStatus.UNKNOWN
                    )
                    step_failure = SafeFailureCategory.from_code(step.failure_code, step.status.value)
                    conn.execute("""INSERT INTO step_records (
                        execution_id,task_id,step_id,operation,status,attempt_count,started_at,ended_at,
                        verification_status,failure_category,duration_seconds
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                                 (execution_id, task.task_id, step.step_id, step.operation, step.status.value,
                                  step.attempts, _iso(started) if started else None,
                                  _iso(ended) if ended else None, step_verification.value,
                                  step_failure, duration))
            return task
        except (TaskStoreError, TaskVersionConflict, ValueError):
            raise

    def list_execution_attempts(self, task_id: str) -> tuple[ExecutionAttemptRecord, ...]:
        task_id = _require_uuid(task_id, "task_id")
        try:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM execution_attempts WHERE task_id=? ORDER BY started_at", (task_id,)).fetchall()
                return tuple(ExecutionAttemptRecord(
                    execution_id=row["execution_id"], task_id=row["task_id"], attempt_id=row["attempt_id"],
                    started_at=_parse_iso(row["started_at"]), ended_at=_parse_iso(row["ended_at"]) if row["ended_at"] else None,
                    status=ExecutionAttemptStatus(row["status"]), verification_status=VerificationStatus(row["verification_status"]),
                    failure_category=row["failure_category"], duration_seconds=row["duration_seconds"],
                ) for row in rows)
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise TaskStoreCorruptionError("execution history is invalid") from exc

    def list_step_records(self, execution_id: str) -> tuple[StepRecord, ...]:
        execution_id = _require_uuid(execution_id, "execution_id")
        try:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM step_records WHERE execution_id=? ORDER BY rowid", (execution_id,)).fetchall()
                return tuple(StepRecord(
                    execution_id=row["execution_id"], task_id=row["task_id"], step_id=row["step_id"],
                    operation=row["operation"], status=StepExecutionStatus(row["status"]),
                    attempt_count=row["attempt_count"],
                    started_at=_parse_iso(row["started_at"]) if row["started_at"] else None,
                    ended_at=_parse_iso(row["ended_at"]) if row["ended_at"] else None,
                    verification_status=VerificationStatus(row["verification_status"]),
                    failure_category=row["failure_category"], duration_seconds=row["duration_seconds"],
                ) for row in rows)
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise TaskStoreCorruptionError("step history is invalid") from exc

    def list_incomplete_tasks(self) -> tuple[TaskRecord, ...]:
        try:
            conn = self._connect()
            try:
                conn.execute("BEGIN")
                placeholders = ",".join("?" for _ in _UNRESOLVED_STATES)
                rows = conn.execute(
                    f"SELECT * FROM tasks WHERE lifecycle_state IN ({placeholders}) ORDER BY updated_at",
                    tuple(sorted(_UNRESOLVED_STATES)),
                ).fetchall()
                records = tuple(self._task_from_row(row) for row in rows)
                for task in records:
                    self._validate_task_references(conn, task)
                conn.commit()
                return records
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except sqlite3.Error as exc:
            raise TaskStoreError("incomplete task discovery failed") from exc

    def get_task_verification_status(self, task_id: str) -> VerificationStatus:
        return self.get_stored_task(task_id).verification_status

    def record_artifact_manifest(self, manifest: ArtifactManifest) -> ArtifactManifest:
        if not isinstance(manifest, ArtifactManifest):
            raise TypeError("manifest must be an ArtifactManifest")
        values = (
            manifest.artifact_id, manifest.task_id, manifest.content_sha256, manifest.size_bytes,
            manifest.media_type, manifest.storage_ref, manifest.readiness_state,
            manifest.access_policy_ref, _json(dict(manifest.retention_metadata)),
        )
        try:
            with self._transaction() as conn:
                self._read_task_row(conn, manifest.task_id)
                existing = conn.execute("SELECT * FROM artifact_manifests WHERE artifact_id=?", (manifest.artifact_id,)).fetchone()
                if existing:
                    existing_values = tuple(existing[key] for key in (
                        "artifact_id", "task_id", "content_sha256", "size_bytes", "media_type",
                        "storage_ref", "readiness_state", "access_policy_ref", "retention_json",
                    ))
                    if existing_values != values:
                        raise DuplicateTaskError("artifact ID already exists with different metadata")
                    return manifest
                conn.execute("""INSERT INTO artifact_manifests (
                    artifact_id,task_id,content_sha256,size_bytes,media_type,storage_ref,
                    readiness_state,access_policy_ref,retention_json
                ) VALUES (?,?,?,?,?,?,?,?,?)""", values)
            return manifest
        except (TaskStoreError, ValueError):
            raise
        except sqlite3.IntegrityError as exc:
            raise TaskStoreError("artifact manifest references an unknown task") from exc

    def get_artifact_manifest(self, artifact_id: str) -> ArtifactManifest:
        _require_code(artifact_id, "artifact_id")
        try:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM artifact_manifests WHERE artifact_id=?", (artifact_id,)).fetchone()
                if row is None:
                    raise TaskNotFoundError("artifact manifest does not exist")
                return ArtifactManifest(
                    artifact_id=row["artifact_id"], task_id=row["task_id"],
                    content_sha256=row["content_sha256"], size_bytes=row["size_bytes"],
                    media_type=row["media_type"], storage_ref=row["storage_ref"],
                    readiness_state=row["readiness_state"], access_policy_ref=row["access_policy_ref"],
                    retention_metadata=tuple(sorted(json.loads(row["retention_json"]).items())),
                )
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise TaskStoreCorruptionError("artifact manifest failed validation") from exc

    def publish_checkpoint(
        self, task_id: str, *, expected_version: int, checkpoint: CheckpointRecord,
    ) -> TaskRecord:
        task_id = _require_uuid(task_id, "task_id")
        if checkpoint.task_id != task_id:
            raise ValueError("checkpoint task ID does not match requested task")
        try:
            with self._transaction() as conn:
                current = self._task_from_row(self._read_task_row(conn, task_id))
                if current.version != expected_version:
                    raise TaskVersionConflict(
                        f"expected task version {expected_version}, current version is {current.version}"
                    )
                candidate = current.with_checkpoint(
                    ArtifactRef(checkpoint.checkpoint_id, "checkpoint"),
                    expected_version=expected_version,
                    now=max(current.updated_at, checkpoint.created_at),
                )
                if checkpoint.task_version != candidate.version:
                    raise ValueError("checkpoint task_version must match the resulting task version")
                if checkpoint.contract_version != candidate.contract_version:
                    raise ValueError("checkpoint contract version is incompatible with task")
                for step_id in checkpoint.completed_step_refs:
                    if step_id not in {step.step_id for step in current.steps}:
                        raise ValueError("checkpoint references an undeclared task step")
                self._update_task_row(conn, candidate, expected_version=expected_version)
                conn.execute("""INSERT INTO checkpoints (
                    checkpoint_id,task_id,task_version,safe_boundary,completed_step_refs_json,
                    contract_version,compatibility_version,created_at
                ) VALUES (?,?,?,?,?,?,?,?)""",
                             (checkpoint.checkpoint_id, task_id, checkpoint.task_version,
                              checkpoint.safe_boundary, _json(checkpoint.completed_step_refs),
                              checkpoint.contract_version, checkpoint.compatibility_version,
                              _iso(checkpoint.created_at)))
                for artifact_id in checkpoint.artifact_manifest_refs:
                    conn.execute("INSERT INTO checkpoint_artifacts(checkpoint_id,artifact_id) VALUES (?,?)",
                                 (checkpoint.checkpoint_id, artifact_id))
                return candidate
        except (TaskStoreError, TaskVersionConflict, ValueError):
            raise
        except sqlite3.IntegrityError as exc:
            raise TaskStoreError("checkpoint references missing task or artifact metadata") from exc

    def get_latest_checkpoint(self, task_id: str) -> CheckpointRecord | None:
        task_id = _require_uuid(task_id, "task_id")
        try:
            conn = self._connect()
            try:
                conn.execute("BEGIN")
                row = conn.execute(
                    "SELECT * FROM checkpoints WHERE task_id=? ORDER BY task_version DESC, created_at DESC LIMIT 1",
                    (task_id,),
                ).fetchone()
                if row is None:
                    return None
                artifacts = tuple(item[0] for item in conn.execute(
                    "SELECT artifact_id FROM checkpoint_artifacts WHERE checkpoint_id=? ORDER BY artifact_id",
                    (row["checkpoint_id"],),
                ).fetchall())
                conn.commit()
                return CheckpointRecord(
                    checkpoint_id=row["checkpoint_id"], task_id=row["task_id"],
                    task_version=row["task_version"], safe_boundary=row["safe_boundary"],
                    completed_step_refs=tuple(json.loads(row["completed_step_refs_json"])),
                    contract_version=row["contract_version"], compatibility_version=row["compatibility_version"],
                    artifact_manifest_refs=artifacts, created_at=_parse_iso(row["created_at"]),
                )
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise TaskStoreCorruptionError("checkpoint metadata failed validation") from exc

    def record_external_action(
        self, action: ExternalActionRecord, *, expected_version: int,
    ) -> TaskRecord:
        if not isinstance(action, ExternalActionRecord):
            raise TypeError("action must be an ExternalActionRecord")
        try:
            with self._transaction() as conn:
                current = self._task_from_row(self._read_task_row(conn, action.task_id))
                if current.version != expected_version:
                    raise TaskVersionConflict(
                        f"expected task version {expected_version}, current version is {current.version}"
                    )
                if action.step_id and action.step_id not in {step.step_id for step in current.steps}:
                    raise ValueError("external action references an undeclared task step")
                existing = conn.execute(
                    "SELECT * FROM external_actions WHERE task_id=? AND action_id=?",
                    (action.task_id, action.action_id),
                ).fetchone()
                if existing is None:
                    if action.status != SideEffectStatus.PREPARED:
                        raise ValueError("an action ledger must start in PREPARED state")
                else:
                    previous_status = SideEffectStatus(existing["status"])
                    allowed = {
                        SideEffectStatus.PREPARED: {SideEffectStatus.IN_FLIGHT},
                        SideEffectStatus.IN_FLIGHT: {
                            SideEffectStatus.CONFIRMED,
                            SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION,
                        },
                        SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION: {SideEffectStatus.RECONCILED},
                    }
                    next_statuses = set(allowed.get(previous_status, set()))
                    if previous_status == SideEffectStatus.IN_FLIGHT and not action.required:
                        next_statuses.add(SideEffectStatus.FAILED)
                    if action.status not in next_statuses:
                        raise ValueError("invalid external-action ledger state transition")
                    immutable_fields = (
                        ("step_id", action.step_id),
                        ("idempotency_key", action.idempotency_key),
                        ("action_classification", action.action_classification.value),
                        ("request_digest", action.request_digest),
                        ("execution_id", action.execution_id),
                        ("authorization_decision", action.authorization_decision),
                        ("approval_ref", action.approval_ref),
                        ("required", int(action.required)),
                    )
                    if any(existing[name] != value for name, value in immutable_fields):
                        raise ValueError("external-action identity metadata cannot change")
                    if _parse_iso(existing["created_at"]) != action.created_at:
                        raise ValueError("external-action creation timestamp cannot change")
                condition = ExternalActionCondition(
                    action.action_id, action.status, required=action.required,
                    idempotency_key=action.idempotency_key,
                )
                candidate = current.record_side_effect(
                    condition, expected_version=expected_version, now=max(current.updated_at, action.updated_at),
                )
                self._update_task_row(conn, candidate, expected_version=expected_version)
                conn.execute("""INSERT INTO external_actions (
                    task_id,action_id,step_id,idempotency_key,action_classification,status,
                    request_digest,result_ref,reconciliation_status,required,updated_at,execution_id,
                authorization_decision,approval_ref,created_at,reconciliation_outcome,reconciled_at,
                reconciliation_evidence_ref,reconciled_by
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(task_id,action_id) DO UPDATE SET
                    step_id=excluded.step_id,idempotency_key=excluded.idempotency_key,
                    action_classification=excluded.action_classification,status=excluded.status,
                    request_digest=excluded.request_digest,result_ref=excluded.result_ref,
                    reconciliation_status=excluded.reconciliation_status,required=excluded.required,
                    updated_at=excluded.updated_at,execution_id=excluded.execution_id,
                    authorization_decision=excluded.authorization_decision,approval_ref=excluded.approval_ref,
                    created_at=excluded.created_at,reconciliation_outcome=excluded.reconciliation_outcome,
                    reconciled_at=excluded.reconciled_at,
                    reconciliation_evidence_ref=excluded.reconciliation_evidence_ref,
                    reconciled_by=excluded.reconciled_by""",
                             (action.task_id, action.action_id, action.step_id, action.idempotency_key,
                              action.action_classification.value, action.status.value, action.request_digest,
                              action.result_ref, action.reconciliation_status, int(action.required),
                              _iso(action.updated_at), action.execution_id, action.authorization_decision,
                              action.approval_ref, _iso(action.created_at), action.reconciliation_outcome,
                              _iso(action.reconciled_at) if action.reconciled_at else None,
                              action.reconciliation_evidence_ref, action.reconciled_by))
            return candidate
        except (TaskStoreError, TaskVersionConflict, ValueError):
            raise
        except sqlite3.IntegrityError as exc:
            raise TaskStoreError("external action violates task or idempotency references") from exc

    @staticmethod
    def _approval_from_row(row: sqlite3.Row) -> ApprovalAuditRecord:
        return ApprovalAuditRecord(
            request_id=row["request_id"], task_id=row["task_id"], step_id=row["step_id"],
            execution_id=row["execution_id"], action_id=row["action_id"], operation=row["operation"],
            classification=row["classification"], request_digest=row["request_digest"],
            target_digest=row["target_digest"], policy_version=row["policy_version"],
            application_session_id=row["application_session_id"], state=row["state"],
            decision_source=row["decision_source"], created_at=_parse_iso(row["created_at"]),
            expires_at=_parse_iso(row["expires_at"]),
            decision_at=_parse_iso(row["decision_at"]) if row["decision_at"] else None,
            consumed_at=_parse_iso(row["consumed_at"]) if row["consumed_at"] else None,
            revoked_at=_parse_iso(row["revoked_at"]) if row["revoked_at"] else None,
            revocation_reason=row["revocation_reason"], supersedes_request_id=row["supersedes_request_id"],
            interaction_ref=row["interaction_ref"],
        )

    def create_approval_request(self, request: ApprovalAuditRecord) -> ApprovalAuditRecord:
        if request.state != "PENDING":
            raise ValueError("approval requests must be created PENDING")
        try:
            with self._transaction() as conn:
                declared = conn.execute("SELECT operation FROM task_steps WHERE task_id=? AND step_id=?",
                                        (request.task_id, request.step_id)).fetchone()
                if declared is None or declared["operation"] != request.operation:
                    raise ValueError("approval request does not match a declared task step")
                active = conn.execute("SELECT 1 FROM execution_attempts WHERE execution_id=? AND task_id=? AND status='RUNNING'",
                                      (request.execution_id, request.task_id)).fetchone()
                if active is None:
                    raise ValueError("approval request requires an active execution")
                conn.execute("""INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    request.request_id, request.task_id, request.step_id, request.execution_id,
                    request.action_id, request.operation, request.classification, request.request_digest,
                    request.target_digest, request.policy_version, request.application_session_id,
                    request.state, request.decision_source, _iso(request.created_at), _iso(request.expires_at),
                    _iso(request.decision_at) if request.decision_at else None,
                    _iso(request.consumed_at) if request.consumed_at else None,
                    _iso(request.revoked_at) if request.revoked_at else None, request.revocation_reason,
                    request.supersedes_request_id, request.interaction_ref,
                ))
            return request
        except sqlite3.IntegrityError as exc:
            raise TaskStoreError("approval request conflicts with stored state") from exc

    def get_approval_request(self, request_id: str) -> ApprovalAuditRecord | None:
        request_id = _require_uuid(request_id, "request_id")
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM approvals WHERE request_id=?", (request_id,)).fetchone()
            return self._approval_from_row(row) if row else None
        finally:
            conn.close()

    def list_approval_history(self, task_id: str) -> tuple[ApprovalAuditRecord, ...]:
        task_id = _require_uuid(task_id, "task_id")
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM approvals WHERE task_id=? ORDER BY created_at,request_id", (task_id,)).fetchall()
            return tuple(self._approval_from_row(row) for row in rows)
        finally:
            conn.close()

    def list_all_pending_approvals(self, application_session_id: str | None = None) -> tuple[ApprovalAuditRecord, ...]:
        conn = self._connect()
        try:
            if application_session_id is None:
                rows = conn.execute("SELECT * FROM approvals WHERE state IN ('PENDING','APPROVED') ORDER BY created_at").fetchall()
            else:
                rows = conn.execute("SELECT * FROM approvals WHERE state IN ('PENDING','APPROVED') AND application_session_id=? ORDER BY created_at",
                                    (application_session_id,)).fetchall()
            return tuple(self._approval_from_row(row) for row in rows)
        finally:
            conn.close()

    def invalidate_approval_sessions(self, active_session_id: str, *, at: datetime) -> int:
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute("UPDATE approvals SET state='CANCELLED',decision_source='session_restart',decision_at=? "
                                   "WHERE state IN ('PENDING','APPROVED') AND consumed_at IS NULL AND application_session_id<>?",
                                   (_iso(at), active_session_id))
                return cur.rowcount
        finally:
            conn.close()

    def transition_approval(self, request_id: str, state: str, *, at: datetime,
                             source: str | None = None, reason: str | None = None,
                             supersedes_request_id: str | None = None) -> ApprovalAuditRecord:
        if state not in {"APPROVED", "DENIED", "EXPIRED", "REVOKED", "CANCELLED", "SUPERSEDED"}:
            raise ValueError("invalid approval transition")
        if source not in {"trusted_voice_handler", "trusted_desktop_panel", "system", "session_restart"}:
            raise ValueError("approval decision source must be an allow-listed code")
        allowed_reasons = {None, "task_cancelled", "application_shutdown", "interaction_timeout", "user_interruption",
                           "user_revoked", "policy_changed"}
        if reason not in allowed_reasons:
            raise ValueError("approval reason must be an allow-listed code")
        with self._transaction() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE request_id=?", (request_id,)).fetchone()
            if row is None:
                raise TaskNotFoundError("approval request not found")
            allowed_states = {"PENDING"}
            if state in {"CANCELLED", "REVOKED", "SUPERSEDED", "EXPIRED"}:
                allowed_states.add("APPROVED")
            if row["state"] not in allowed_states:
                raise TaskStoreError("approval request is no longer pending")
            conn.execute("""UPDATE approvals SET state=?,decision_source=?,decision_at=?,revoked_at=?,
                revocation_reason=?,supersedes_request_id=? WHERE request_id=? AND state=?""",
                         (state, source, _iso(at), _iso(at) if state == "REVOKED" else None,
                          reason, supersedes_request_id, request_id, row["state"]))
            updated = conn.execute("SELECT * FROM approvals WHERE request_id=?", (request_id,)).fetchone()
            return self._approval_from_row(updated)

    def consume_approval_and_prepare_action(
        self, request: ApprovalAuditRecord, action: ExternalActionRecord, *,
        now: datetime, expected_task_version: int, active_session_id: str,
    ) -> TaskRecord:
        """Atomically consume exact approval and create PREPARED action/task state."""
        if action.status != SideEffectStatus.PREPARED or action.approval_ref != request.request_id:
            raise ValueError("approval consumption requires its matching PREPARED action")
        now = _utc(now, "now")
        try:
            with self._transaction() as conn:
                row = conn.execute("SELECT * FROM approvals WHERE request_id=?", (request.request_id,)).fetchone()
                if row is None:
                    raise TaskNotFoundError("approval request not found")
                stored = self._approval_from_row(row)
                if (stored.state != "APPROVED" or stored.consumed_at is not None or stored.revoked_at is not None
                        or stored.expires_at <= now or stored.application_session_id != active_session_id
                        or stored.application_session_id != request.application_session_id
                        or stored.task_id != action.task_id or stored.step_id != action.step_id
                        or stored.execution_id != action.execution_id or stored.action_id != action.action_id
                        or stored.operation != request.operation
                        or stored.request_digest != action.request_digest
                        or stored.target_digest != request.target_digest
                        or stored.policy_version != request.policy_version
                        or stored.classification != action.action_classification.value):
                    raise TaskStoreError("approval is stale, mismatched, expired, or consumed")
                current = self._task_from_row(self._read_task_row(conn, action.task_id))
                if current.version != expected_task_version:
                    raise TaskVersionConflict("task version changed before approval consumption")
                declared_step = next((step for step in current.steps if step.step_id == action.step_id), None)
                if declared_step is None or declared_step.operation != stored.operation:
                    raise ValueError("approval action does not match its declared task operation")
                candidate = current.record_side_effect(
                    ExternalActionCondition(action.action_id, SideEffectStatus.PREPARED,
                                            required=action.required, idempotency_key=action.idempotency_key),
                    expected_version=expected_task_version,
                    now=max(current.updated_at, action.updated_at),
                )
                self._update_task_row(conn, candidate, expected_version=expected_task_version)
                conn.execute("""INSERT INTO external_actions (
                    task_id,action_id,step_id,idempotency_key,action_classification,status,request_digest,
                    result_ref,reconciliation_status,required,updated_at,execution_id,authorization_decision,
                    approval_ref,created_at,reconciliation_outcome,reconciled_at,reconciliation_evidence_ref,reconciled_by
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(task_id,action_id) DO UPDATE SET
                    step_id=excluded.step_id,idempotency_key=excluded.idempotency_key,
                    action_classification=excluded.action_classification,status=excluded.status,
                    request_digest=excluded.request_digest,result_ref=excluded.result_ref,
                    reconciliation_status=excluded.reconciliation_status,required=excluded.required,
                    updated_at=excluded.updated_at,execution_id=excluded.execution_id,
                    authorization_decision=excluded.authorization_decision,approval_ref=excluded.approval_ref,
                    created_at=excluded.created_at""", (
                    action.task_id, action.action_id, action.step_id, action.idempotency_key,
                    action.action_classification.value, action.status.value, action.request_digest,
                    action.result_ref, action.reconciliation_status, int(action.required), _iso(action.updated_at),
                    action.execution_id, action.authorization_decision, action.approval_ref,
                    _iso(action.created_at), action.reconciliation_outcome,
                    _iso(action.reconciled_at) if action.reconciled_at else None,
                    action.reconciliation_evidence_ref, action.reconciled_by,
                ))
                changed = conn.execute("UPDATE approvals SET state='CONSUMED',consumed_at=? WHERE request_id=? AND state='APPROVED' AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at>?",
                                       (_iso(now), request.request_id, _iso(now))).rowcount
                if changed != 1:
                    raise TaskStoreError("approval could not be atomically consumed")
            return candidate
        except (TaskStoreError, TaskVersionConflict, ValueError):
            raise
        except sqlite3.IntegrityError as exc:
            raise TaskStoreError("approval/action transaction violates durable constraints") from exc

    def list_external_actions(self, task_id: str) -> tuple[ExternalActionRecord, ...]:
        task_id = _require_uuid(task_id, "task_id")
        try:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM external_actions WHERE task_id=? ORDER BY action_id", (task_id,)).fetchall()
                return tuple(self._external_action_from_row(row) for row in rows)
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise TaskStoreCorruptionError("external-action metadata failed validation") from exc

    @staticmethod
    def _external_action_from_row(row: sqlite3.Row) -> ExternalActionRecord:
        return ExternalActionRecord(
            action_id=row["action_id"], task_id=row["task_id"], step_id=row["step_id"],
            idempotency_key=row["idempotency_key"],
            action_classification=ActionClassification(row["action_classification"]),
            status=SideEffectStatus(row["status"]), request_digest=row["request_digest"],
            result_ref=row["result_ref"], reconciliation_status=row["reconciliation_status"],
            required=bool(row["required"]), updated_at=_parse_iso(row["updated_at"]),
            execution_id=row["execution_id"], authorization_decision=row["authorization_decision"],
            approval_ref=row["approval_ref"], created_at=_parse_iso(row["created_at"]),
            reconciliation_outcome=row["reconciliation_outcome"],
            reconciled_at=_parse_iso(row["reconciled_at"]) if row["reconciled_at"] else None,
            reconciliation_evidence_ref=row["reconciliation_evidence_ref"],
            reconciled_by=row["reconciled_by"],
        )

    def get_external_action(self, task_id: str, action_id: str) -> ExternalActionRecord | None:
        task_id = _require_uuid(task_id, "task_id")
        action_id = _require_code(action_id, "action_id")
        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM external_actions WHERE task_id=? AND action_id=?",
                    (task_id, action_id),
                ).fetchone()
                return self._external_action_from_row(row) if row else None
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise TaskStoreCorruptionError("external-action metadata failed validation") from exc

    def get_external_action_by_idempotency_key(
        self, task_id: str, idempotency_key: str,
    ) -> ExternalActionRecord | None:
        task_id = _require_uuid(task_id, "task_id")
        idempotency_key = _require_code(idempotency_key, "idempotency_key")
        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM external_actions WHERE task_id=? AND idempotency_key=?",
                    (task_id, idempotency_key),
                ).fetchone()
                return self._external_action_from_row(row) if row else None
            finally:
                conn.close()
        except TaskStoreError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise TaskStoreCorruptionError("external-action metadata failed validation") from exc

    def close(self) -> None:
        """Connections are operation-scoped; retained for backend-neutral callers."""


def default_task_store_path() -> Path:
    """Return the user's non-roaming local application-data path."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            raise TaskStoreError("LOCALAPPDATA is unavailable")
        if base.startswith(("\\\\", "//")):
            raise TaskStoreError("LOCALAPPDATA resolves to a network location")
        return Path(base) / "Jarvis MK37" / "tasks.sqlite3"
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return root / "jarvis-mk37" / "tasks.sqlite3"


_default_store: SQLiteTaskStore | None = None
_default_store_lock = threading.Lock()


def get_default_task_store() -> SQLiteTaskStore:
    """Lazily construct the application-local store; importing creates no files."""
    global _default_store
    if _default_store is None:
        with _default_store_lock:
            if _default_store is None:
                _default_store = SQLiteTaskStore(default_task_store_path())
    return _default_store
