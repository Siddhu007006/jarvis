"""Durable approval domain and conversational provider contracts.

This module deliberately does not turn ASR text into authorization. A future
trusted interaction handler must resolve an explicit decision to one active
request and provide the interaction reference before it can approve anything.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, Protocol
from uuid import UUID, uuid4

from core.task_contract import ActionClassification
from core.task_store import ApprovalAuditRecord, ExternalActionRecord, TaskStore


class ApprovalState(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"
    CANCELLED = "CANCELLED"
    CONSUMED = "CONSUMED"
    SUPERSEDED = "SUPERSEDED"


class ApprovalDecisionType(str, Enum):
    APPROVE = "APPROVE"
    DENY = "DENY"
    REQUEST_DETAILS = "REQUEST_DETAILS"
    MODIFY_PROPOSAL = "MODIFY_PROPOSAL"
    AMBIGUOUS = "AMBIGUOUS"


def _safe_json(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite values cannot be approved")
        return value
    if isinstance(value, (list, tuple)):
        return [_safe_json(item) for item in value]
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("approval digest objects require string keys")
        return {key: _safe_json(value[key]) for key in sorted(value)}
    raise ValueError(f"unsupported approval digest value: {type(value).__name__}")


@dataclass(frozen=True)
class ApprovalRequest:
    request_id: str
    task_id: str
    step_id: str
    execution_id: str
    action_id: str
    operation: str
    classification: ActionClassification
    request_digest: str
    target_digest: str
    policy_version: str
    application_session_id: str
    created_at: datetime
    expires_at: datetime
    state: ApprovalState = ApprovalState.PENDING
    interaction_ref: str | None = None
    supersedes_request_id: str | None = None

    def __post_init__(self):
        for name in ("request_id", "task_id", "execution_id"):
            object.__setattr__(self, name, str(UUID(getattr(self, name))))
        if not isinstance(self.classification, ActionClassification):
            object.__setattr__(self, "classification", ActionClassification(self.classification))
        if not isinstance(self.state, ApprovalState):
            object.__setattr__(self, "state", ApprovalState(self.state))
        for name in ("request_digest", "target_digest"):
            digest = getattr(self, name)
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError(f"{name} must be lowercase SHA-256")
        for name in ("step_id", "action_id", "operation", "policy_version", "application_session_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value or len(value) > 64:
                raise ValueError(f"invalid {name}")
        if self.interaction_ref is not None and (not self.interaction_ref or len(self.interaction_ref) > 128):
            raise ValueError("invalid interaction reference")
        if self.supersedes_request_id is not None:
            object.__setattr__(self, "supersedes_request_id", str(UUID(self.supersedes_request_id)))
        for name in ("created_at", "expires_at"):
            val = getattr(self, name)
            if val.tzinfo is None:
                raise ValueError("approval timestamps must be timezone-aware")
            object.__setattr__(self, name, val.astimezone(timezone.utc))
        if self.expires_at <= self.created_at:
            raise ValueError("approval expiry must follow creation")

    @staticmethod
    def digest(*, task_id: str, step_id: str, execution_id: str, action_id: str,
               operation: str, classification: ActionClassification,
               arguments: Mapping[str, Any], target: Any, policy_version: str) -> tuple[str, str]:
        target_json = json.dumps(_safe_json(target), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        target_digest = hashlib.sha256(target_json.encode("utf-8")).hexdigest()
        request_json = json.dumps(_safe_json({
            "task_id": str(UUID(task_id)), "step_id": step_id, "execution_id": str(UUID(execution_id)),
            "action_id": action_id, "operation": operation, "classification": classification.value,
            "arguments": arguments, "target_digest": target_digest, "policy_version": policy_version,
        }), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(request_json.encode("utf-8")).hexdigest(), target_digest

    def audit_record(self, *, decision_source: str | None = None) -> ApprovalAuditRecord:
        return ApprovalAuditRecord(
            self.request_id, self.task_id, self.step_id, self.execution_id, self.action_id,
            self.operation, self.classification.value, self.request_digest, self.target_digest,
            self.policy_version, self.application_session_id, self.state.value, decision_source,
            self.created_at, self.expires_at, supersedes_request_id=self.supersedes_request_id,
            interaction_ref=self.interaction_ref,
        )


@dataclass(frozen=True)
class ApprovalDecision:
    decision: ApprovalDecisionType
    request_id: str
    interaction_ref: str
    source: str = "trusted_voice_handler"


class ApprovalProvider(Protocol):
    def create_request(self, request: ApprovalRequest) -> ApprovalRequest: ...
    def get_pending(self, request_id: str) -> ApprovalRequest | None: ...
    def list_pending(self) -> tuple[ApprovalRequest, ...]: ...
    def record_decision(self, decision: ApprovalDecision) -> ApprovalRequest: ...
    def cancel(self, request_id: str, reason: str = "cancelled") -> ApprovalRequest: ...
    def supersede(self, request_id: str, replacement: ApprovalRequest) -> ApprovalRequest: ...
    def revoke(self, request_id: str, reason: str = "revoked") -> ApprovalRequest: ...
    def expire(self, now: datetime | None = None) -> int: ...
    def consume_for_action(self, request_id: str, action: ExternalActionRecord,
                           *, expected_task_version: int) -> Any: ...
    def history(self, task_id: str) -> tuple[ApprovalAuditRecord, ...]: ...


class ConversationalApprovalHandler(Protocol):
    """Future trusted ASR/NLU adapter; implementation is intentionally deferred."""
    def announce_and_await(self, request: ApprovalRequest, timeout_seconds: float) -> ApprovalDecision: ...


class DurableApprovalProvider:
    """Session-scoped approval lifecycle backed by the existing TaskStore."""
    def __init__(self, store: TaskStore, application_session_id: str, *, decision_source="trusted_voice_handler"):
        if decision_source not in {"trusted_voice_handler", "trusted_desktop_panel"}:
            raise ValueError("unknown trusted approval interaction source")
        self._store = store
        self._decision_source = decision_source
        self.application_session_id = application_session_id
        self._store.invalidate_approval_sessions(application_session_id, at=datetime.now(timezone.utc))

    def create_request(self, request: ApprovalRequest) -> ApprovalRequest:
        if request.application_session_id != self.application_session_id or request.state != ApprovalState.PENDING:
            raise ValueError("approval request has wrong session or initial state")
        self._store.create_approval_request(request.audit_record())
        return request

    def get_pending(self, request_id: str) -> ApprovalRequest | None:
        record = self._store.get_approval_request(request_id)
        if record is None or record.state != ApprovalState.PENDING or record.application_session_id != self.application_session_id:
            return None
        return _request_from_audit(record)

    def list_pending(self) -> tuple[ApprovalRequest, ...]:
        """Return active requests for this session for ambiguity checks."""
        rows = self._store.list_all_pending_approvals(self.application_session_id)
        return tuple(_request_from_audit(row) for row in rows if row.state == ApprovalState.PENDING.value)

    def record_decision(self, decision: ApprovalDecision) -> ApprovalRequest:
        if not isinstance(decision.decision, ApprovalDecisionType):
            raise ValueError("decision must be a typed explicit intent")
        if decision.source != self._decision_source:
            raise ValueError("approval decisions must come from the trusted interaction handler")
        current = self.get_pending(decision.request_id)
        if current is None or current.interaction_ref != decision.interaction_ref:
            raise ValueError("decision does not match an active interaction")
        if decision.decision in {ApprovalDecisionType.REQUEST_DETAILS, ApprovalDecisionType.MODIFY_PROPOSAL,
                                 ApprovalDecisionType.AMBIGUOUS}:
            if decision.decision == ApprovalDecisionType.MODIFY_PROPOSAL:
                raise ValueError("a modified proposal must be supplied to supersede the active request")
            return current
        state = ApprovalState.APPROVED if decision.decision == ApprovalDecisionType.APPROVE else ApprovalState.DENIED
        updated = self._store.transition_approval(current.request_id, state.value,
                                                  at=datetime.now(timezone.utc), source=decision.source)
        return _request_from_audit(updated)

    def cancel(self, request_id: str, reason: str = "task_cancelled") -> ApprovalRequest:
        if reason not in {"task_cancelled", "application_shutdown", "interaction_timeout", "user_interruption"}:
            raise ValueError("cancellation reason must be an allow-listed code")
        row = self._store.transition_approval(request_id, "CANCELLED", at=datetime.now(timezone.utc),
                                              source="system", reason=reason)
        return _request_from_audit(row)

    def revoke(self, request_id: str, reason: str = "user_revoked") -> ApprovalRequest:
        if reason not in {"user_revoked", "policy_changed", "task_cancelled"}:
            raise ValueError("revocation reason must be an allow-listed code")
        row = self._store.transition_approval(request_id, "REVOKED", at=datetime.now(timezone.utc),
                                              source="trusted_voice_handler", reason=reason)
        return _request_from_audit(row)

    def supersede(self, request_id: str, replacement: ApprovalRequest) -> ApprovalRequest:
        if replacement.application_session_id != self.application_session_id:
            raise ValueError("replacement belongs to another session")
        prior = self._store.get_approval_request(request_id)
        if prior is None or replacement.task_id != prior.task_id:
            raise ValueError("replacement must remain scoped to the same task")
        if replacement.request_id == request_id:
            raise ValueError("replacement must have a new request ID")
        from dataclasses import replace
        replacement = replace(replacement, supersedes_request_id=request_id)
        self._store.transition_approval(request_id, "SUPERSEDED", at=datetime.now(timezone.utc),
                                        source="trusted_voice_handler", supersedes_request_id=replacement.request_id)
        return self.create_request(replacement)

    def expire(self, now: datetime | None = None) -> int:
        now = now or datetime.now(timezone.utc)
        # Each transition is compare-and-swap from PENDING; racing decisions fail closed.
        count = 0
        for row in self._store.list_all_pending_approvals(self.application_session_id):
            if row.expires_at <= now:
                self._store.transition_approval(row.request_id, "EXPIRED", at=now, source="system")
                count += 1
        return count

    def consume_for_action(self, request_id: str, action: ExternalActionRecord,
                           *, expected_task_version: int):
        request = self._store.get_approval_request(request_id)
        if request is None or request.application_session_id != self.application_session_id:
            raise ValueError("approval is unavailable in this application session")
        return self._store.consume_approval_and_prepare_action(
            request, action, now=datetime.now(timezone.utc), expected_task_version=expected_task_version,
            active_session_id=self.application_session_id,
        )

    def history(self, task_id: str) -> tuple[ApprovalAuditRecord, ...]:
        return tuple(row for row in self._store.list_approval_history(task_id)
                     if row.application_session_id == self.application_session_id)


def _request_from_audit(row: ApprovalAuditRecord) -> ApprovalRequest:
    return ApprovalRequest(
        row.request_id, row.task_id, row.step_id, row.execution_id, row.action_id, row.operation,
        ActionClassification(row.classification), row.request_digest, row.target_digest,
        row.policy_version, row.application_session_id, row.created_at, row.expires_at,
        ApprovalState(row.state), row.interaction_ref, row.supersedes_request_id,
    )


class DefaultDenyApprovalProvider:
    """Production-safe placeholder until a trusted interaction handler is wired."""
    def create_request(self, _request): raise PermissionError("voice approval handler unavailable")
    def get_pending(self, _request_id): return None
    def list_pending(self): return ()
    def record_decision(self, _decision): raise PermissionError("voice approval handler unavailable")
    def cancel(self, *_args, **_kwargs): raise PermissionError("voice approval handler unavailable")
    def supersede(self, *_args, **_kwargs): raise PermissionError("voice approval handler unavailable")
    def revoke(self, *_args, **_kwargs): raise PermissionError("voice approval handler unavailable")
    def expire(self, *_args, **_kwargs): return 0
    def consume_for_action(self, *_args, **_kwargs): raise PermissionError("voice approval handler unavailable")
    def history(self, *_args, **_kwargs): return ()
