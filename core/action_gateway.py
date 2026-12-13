"""Fail-closed authorization and dispatch boundary for local Jarvis actions.

This module stores only opaque action metadata and digests. It does not store
tool arguments or results, schedule work, transfer ownership, or promise
exactly-once effects in third-party systems.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Protocol
from uuid import UUID, uuid4

from core.task_contract import (
    ActionClassification,
    ExecutionLocation,
    SideEffectStatus,
    TaskState,
)
from core.task_lifecycle_adapter import TaskLifecycleAdapter, TaskTrackingStatus
from core.task_store import ExternalActionRecord, TaskStore

log = logging.getLogger(__name__)

_SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
LOCAL_DEVICE_OWNER = "local-device"
_DESKTOP_OPERATIONS = frozenset({
    "desktop_open_app", "desktop_focus_window", "desktop_minimize_window",
    "desktop_media", "desktop_scroll", "desktop_close_window",
})
_LEGACY_OPERATIONS = frozenset({
    "focus_window", "browser_open", "key_press", "mouse_click",
    "mouse_move", "scroll", "screenshot", "file_create", "window_manage",
})


class ActionGatewayError(RuntimeError):
    """Base class for safe, content-free gateway failures."""


class ActionRejected(ActionGatewayError):
    """The invocation failed authorization or policy checks before dispatch."""


class ActionExecutionUncertain(ActionGatewayError):
    """Dispatch began but the outcome could not be durably confirmed."""


class IdempotencyConflict(ActionRejected):
    """An idempotency key was reused for a different request digest."""


class ActionNeedsReconciliation(ActionRejected):
    """An earlier action with the same key is not safe to repeat."""


class ReconciliationOutcome(str, Enum):
    CONFIRMED_COMPLETED = "CONFIRMED_COMPLETED"
    CONFIRMED_NOT_PERFORMED = "CONFIRMED_NOT_PERFORMED"


@dataclass(frozen=True)
class ActionExecutionContext:
    task_id: str
    execution_id: str
    step_id: str
    owner_id: str
    fencing_token: int
    expected_version: int
    authorization_ref: str
    internal_helper: bool = False

    def __post_init__(self) -> None:
        for name in ("task_id", "execution_id"):
            try:
                object.__setattr__(self, name, str(UUID(getattr(self, name))))
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError(f"{name} must be a UUID") from exc
        for name in ("step_id", "owner_id", "authorization_ref"):
            value = getattr(self, name)
            if not isinstance(value, str) or not _SAFE_REF.fullmatch(value):
                raise ValueError(f"{name} must be an opaque safe identifier")
        if (isinstance(self.fencing_token, bool) or not isinstance(self.fencing_token, int)
                or self.fencing_token < 0):
            raise ValueError("fencing_token must be a non-negative integer")
        if isinstance(self.expected_version, bool) or not isinstance(self.expected_version, int) or self.expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer")
        if not isinstance(self.internal_helper, bool):
            raise ValueError("internal_helper must be a boolean")


@dataclass(frozen=True)
class DesktopCommandAuthorization:
    """Trusted desktop ingress binding for an exact owner-requested leaf action."""

    task_id: str
    execution_id: str
    step_id: str
    authorization_ref: str
    request_digest: str

    def matches(self, context, digest):
        return (
            not context.internal_helper
            and context.authorization_ref.startswith("desktop-request:")
            and (self.task_id, self.execution_id, self.step_id, self.authorization_ref, self.request_digest)
            == (context.task_id, context.execution_id, context.step_id, context.authorization_ref, digest)
        )


@dataclass(frozen=True)
class ActionInvocationResult:
    value: Any
    confirmed: bool
    result_ref: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.confirmed, bool):
            raise ValueError("confirmed must be a boolean execution-evidence flag")
        if self.result_ref is not None and not _SAFE_REF.fullmatch(self.result_ref):
            raise ValueError("result_ref must be an opaque safe reference")


@dataclass(frozen=True)
class GatewayResult:
    action_id: str
    status: SideEffectStatus
    value: Any
    invoked: bool
    reused_existing: bool
    result_ref: str | None


@dataclass(frozen=True)
class ActionApprovalRequest:
    task_id: str
    operation: str
    action_digest: str
    target_digest: str


@dataclass(frozen=True)
class ActionApproval:
    approval_ref: str
    task_id: str
    operation: str
    action_digest: str
    target_digest: str
    expires_at: datetime

    def __post_init__(self) -> None:
        if not _SAFE_REF.fullmatch(self.approval_ref):
            raise ValueError("approval_ref must be opaque")
        object.__setattr__(self, "task_id", str(UUID(self.task_id)))
        if not _SAFE_REF.fullmatch(self.operation):
            raise ValueError("approval operation must be a safe registered identifier")
        for name in ("action_digest", "target_digest"):
            digest = getattr(self, name)
            if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
                raise ValueError(f"{name} must be a SHA-256 digest")
        if self.expires_at.tzinfo is None:
            raise ValueError("approval expiry must be timezone-aware")
        object.__setattr__(self, "expires_at", self.expires_at.astimezone(timezone.utc))


class ApprovalProvider(Protocol):
    def get_approval(self, request: ActionApprovalRequest) -> ActionApproval | None: ...


class TaskAuthorizationProvider(Protocol):
    def is_authorized(
        self, task, context: ActionExecutionContext, classification: ActionClassification,
    ) -> bool: ...


class ActionExecutionGateway(Protocol):
    """Technology-independent boundary consumed by execution adapters."""

    def execute(
        self,
        adapter: TaskLifecycleAdapter,
        context: ActionExecutionContext,
        operation: str,
        params: Mapping[str, Any],
        invoke: Callable[[], ActionInvocationResult],
    ) -> GatewayResult: ...

    def reconcile(
        self,
        adapter: TaskLifecycleAdapter,
        context: ActionExecutionContext,
        action_id: str,
        *,
        outcome: ReconciliationOutcome,
        evidence_ref: str,
    ) -> ExternalActionRecord: ...


class DenyConsequentialApprovalProvider:
    """Production default until Jarvis has an exact-action approval UI/API."""

    def get_approval(self, _request: ActionApprovalRequest) -> ActionApproval | None:
        return None


class LocalRequestAuthorizationPolicy:
    """Permit explicitly request-scoped local tasks; never approves effects."""

    def is_authorized(self, task, context, _classification) -> bool:
        return bool(
            task.execution_location == ExecutionLocation.DEVICE_BOUND
            and task.owner_id == LOCAL_DEVICE_OWNER
            and context.owner_id == LOCAL_DEVICE_OWNER
            and task.authorization_ref == context.authorization_ref
            and context.authorization_ref.startswith(("local-request:", "desktop-request:"))
        )


class TrustedActionRegistry:
    """Application-owned classification policy, independent of planner data."""

    def __init__(self, tool_names: tuple[str, ...] | None = None):
        if tool_names is None:
            from core.tools import TOOL_DECLARATIONS
            tool_names = tuple(item["name"] for item in TOOL_DECLARATIONS)
        self._tool_names = frozenset(tool_names) | _LEGACY_OPERATIONS | _DESKTOP_OPERATIONS

    @property
    def registered_operations(self) -> frozenset[str]:
        return self._tool_names

    def classify(self, operation: str, params: Mapping[str, Any]) -> ActionClassification:
        if operation not in self._tool_names:
            return ActionClassification.UNKNOWN

        if operation == "agent_task":
            return ActionClassification.UNKNOWN  # orchestration is not a leaf action
        if operation in {"desktop_open_app", "desktop_focus_window", "desktop_minimize_window", "desktop_scroll"}:
            return ActionClassification.REVERSIBLE
        if operation == "desktop_close_window":
            return ActionClassification.IRREVERSIBLE
        if operation == "desktop_media":
            return (ActionClassification.REVERSIBLE if params.get("action") in ("play", "pause")
                    else ActionClassification.UNKNOWN)
        if operation in {"open_app", "close_app"}:
            # open_app can kill a ghost process before relaunch; close_app
            # forcibly terminates a process and may lose unsaved work.
            return ActionClassification.IRREVERSIBLE
        if operation == "web_search":
            # The operation does not intentionally mutate Jarvis state, but it
            # discloses the query to an external search provider.
            return ActionClassification.DATA_DISCLOSURE
        if operation == "screen_vision":
            # Active-window context can contain personal or confidential data.
            return ActionClassification.DATA_DISCLOSURE
        if operation == "clipboard":
            action = str(params.get("action", "read")).lower()
            if action in {"read", "paste"}:
                return ActionClassification.DATA_DISCLOSURE
            if action in {"write", "copy"}:
                return ActionClassification.IRREVERSIBLE
            return ActionClassification.UNKNOWN
        if operation == "system_control":
            action = str(params.get("action", "")).lower()
            if action in {"battery", "system_info", "volume_get"}:
                return ActionClassification.READ_ONLY
            if action in {"volume_set", "volume_up", "volume_down", "volume_mute", "brightness_set", "wifi_on", "wifi_off"}:
                return ActionClassification.REVERSIBLE
            if action in {"screenshot", "shutdown", "restart", "sleep", "lock", "media_play", "media_pause", "media_next", "media_prev"}:
                return ActionClassification.IRREVERSIBLE
            return ActionClassification.UNKNOWN
        if operation == "computer_control":
            action = str(params.get("action", "")).lower()
            if action == "wait":
                return ActionClassification.READ_ONLY
            if action in {"focus_window", "move", "scroll"}:
                return ActionClassification.REVERSIBLE
            if action == "screenshot":
                return ActionClassification.IRREVERSIBLE  # implementation writes a file
            return ActionClassification.UNKNOWN
        if operation == "ui_control":
            action = str(params.get("action", "")).lower()
            if action in {"list_windows", "list_elements"}:
                return ActionClassification.READ_ONLY
            if action == "get_text":
                return ActionClassification.DATA_DISCLOSURE
            if action == "focus_window":
                return ActionClassification.REVERSIBLE
            return ActionClassification.UNKNOWN
        if operation in {"set_volume_precise", "focus_window", "mouse_move", "scroll"}:
            return ActionClassification.REVERSIBLE
        if operation in {"browser_open", "key_press", "mouse_click", "file_create", "window_manage"}:
            return ActionClassification.UNKNOWN
        if operation == "screenshot":
            return ActionClassification.IRREVERSIBLE
        if operation == "sleep_jarvis":
            return ActionClassification.REVERSIBLE
        if operation == "shutdown_jarvis":
            return ActionClassification.IRREVERSIBLE
        # These registered operations can mutate arbitrary files, windows,
        # application state, or run arbitrary commands. They remain UNKNOWN.
        return ActionClassification.UNKNOWN

    def permission_level(self, operation, params):
        classification = self.classify(operation, params)
        if classification == ActionClassification.READ_ONLY:
            return "L0"
        if classification == ActionClassification.REVERSIBLE:
            if operation == "desktop_open_app" and set(params) == {"app"} and self._bounded_text(params["app"], 120):
                return "L1"
            window = {"hwnd", "pid", "created"}
            if operation in {"desktop_focus_window", "desktop_minimize_window"} and set(params) == window | {"title"}:
                if self._window_target(params) and self._bounded_text(params["title"], 2048):
                    return "L1"
            if operation == "desktop_scroll" and set(params) == window | {"direction"}:
                if self._window_target(params) and params["direction"] in {"up", "down"}:
                    return "L1"
            if operation == "desktop_media":
                if set(params) == {"action", "source"} and self._bounded_text(params["source"], 512):
                    return "L1"
                if set(params) == window | {"action", "control"} and self._window_target(params):
                    control = params["control"]
                    if isinstance(control, list) and 0 < len(control) <= 32 and all(type(value) is int for value in control):
                        return "L1"
            if (operation == "system_control" and set(params) == {"action", "device", "value"}
                    and self._bounded_text(params["device"], 512)):
                value = params["value"]
                if (params["action"] == "volume_set" and type(value) is int and 0 <= value <= 100
                        or params["action"] == "volume_mute" and type(value) is bool):
                    return "L1"
        if (operation == "desktop_close_window" and set(params) == {"hwnd", "pid", "created", "title"}
                and self._window_target(params) and self._bounded_text(params["title"], 2048)):
            return "L2"
        return "L3"

    @staticmethod
    def _bounded_text(value, limit):
        return isinstance(value, str) and 0 < len(value.strip()) <= limit

    @staticmethod
    def _window_target(params):
        return (
            type(params["hwnd"]) is int and params["hwnd"] > 0
            and type(params["pid"]) is int and params["pid"] > 0
            and type(params["created"]) in (int, float) and 0 < params["created"] < 10**11
        )


class LocalActionExecutionGateway:
    """Validates, journals, dispatches, and reconciles a single local action."""

    def __init__(
        self,
        store: TaskStore,
        *,
        registry: TrustedActionRegistry | None = None,
        approvals: ApprovalProvider | None = None,
        authorizer: TaskAuthorizationProvider | None = None,
        clock: Callable[[], datetime] | None = None,
        durable_approvals=None,
        confirm=None,
        owner_command: DesktopCommandAuthorization | None = None,
        voice_approval=None,
    ):
        self._store = store
        self._registry = registry or TrustedActionRegistry()
        self._approvals = approvals or DenyConsequentialApprovalProvider()
        self._authorizer = authorizer or LocalRequestAuthorizationPolicy()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._durable_approvals = durable_approvals
        self._confirm = confirm
        self._owner_command = owner_command
        self._voice_approval = voice_approval
        self._results: dict[tuple[str, str], Any] = {}

    @staticmethod
    def request_digest(operation: str, params: Mapping[str, Any]) -> str:
        if not isinstance(params, Mapping):
            raise ActionRejected("action parameters must be a mapping")
        try:
            canonical = json.dumps(
                {"operation": operation, "params": params}, sort_keys=True,
                ensure_ascii=False, separators=(",", ":"), allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ActionRejected("action parameters cannot be safely fingerprinted") from exc
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _ledger_ids(task_id: str, step_id: str, operation: str, *, helper: bool = False) -> tuple[str, str]:
        slot = "helper" if helper else "primary"
        seed = f"{task_id}\0{step_id}\0{slot}\0{operation}".encode("utf-8")
        digest = hashlib.sha256(seed).hexdigest()[:40]
        return f"act_{digest}", f"idem_{digest}"

    def _validate_context(
        self, adapter: TaskLifecycleAdapter, context: ActionExecutionContext,
        operation: str, params: Mapping[str, Any],
    ):
        if adapter.tracking_status != TaskTrackingStatus.TRACKED:
            raise ActionRejected("action requires a durably tracked task")
        if adapter.durable_store is not self._store:
            raise ActionRejected("task adapter is not attached to the gateway store")
        task = self._store.get_task(context.task_id)
        if adapter.task != task:
            raise ActionRejected("task adapter is stale or differs from durable state")
        if task.version != context.expected_version:
            raise ActionRejected("task version is stale")
        if task.lifecycle_state not in {TaskState.READY, TaskState.RUNNING}:
            raise ActionRejected("task lifecycle state does not permit action execution")
        if task.cancellation_requested:
            raise ActionRejected("task cancellation has been requested")
        if task.has_unresolved_required_side_effects:
            raise ActionNeedsReconciliation("task has an unresolved required action")
        if task.owner_id is None or task.owner_id != context.owner_id:
            raise ActionRejected("execution owner does not match task owner")
        if task.fencing_token != context.fencing_token:
            raise ActionRejected("execution fencing token is stale")
        if task.authorization_ref != context.authorization_ref:
            raise ActionRejected("task authorization reference does not match")
        if adapter.execution_id != context.execution_id:
            raise ActionRejected("execution ID does not match the active task adapter")
        step = next((item for item in task.steps if item.step_id == context.step_id), None)
        helper_allowed = bool(
            context.internal_helper
            and operation == "focus_window"
            and step is not None
            and step.operation in {"computer_control", "ui_control", "type_text", "click_element", "type_into"}
        )
        if step is None or (step.operation != operation and not helper_allowed):
            raise ActionRejected("action is not a declared task step")
        if context.internal_helper and not helper_allowed:
            raise ActionRejected("unregistered internal helper action")
        attempts = self._store.list_execution_attempts(task.task_id)
        if not any(
            item.execution_id == context.execution_id and item.task_id == task.task_id
            and item.attempt_id == task.attempt_id and item.status.value == "RUNNING"
            for item in attempts
        ):
            raise ActionRejected("execution attempt is not active in durable task state")
        actions = self._store.list_external_actions(task.task_id)
        actions_by_step: dict[str, list[ExternalActionRecord]] = {}
        for item in actions:
            if item.step_id:
                actions_by_step.setdefault(item.step_id, []).append(item)
        for dependency in step.dependency_step_ids:
            prior = actions_by_step.get(dependency, ())
            if not prior or any(item.status != SideEffectStatus.CONFIRMED for item in prior):
                raise ActionRejected("task step dependencies are not durably confirmed")
        return task

    def _request_desktop_approval(self, context, action_id, operation, classification, digest):
        from core.approval import ApprovalDecision, ApprovalDecisionType, ApprovalRequest

        now = self._clock()
        request = ApprovalRequest(
            request_id=str(uuid4()), task_id=context.task_id, step_id=context.step_id,
            execution_id=context.execution_id, action_id=action_id, operation=operation,
            classification=classification, request_digest=digest, target_digest=digest,
            policy_version="desktop-mvp-v2", application_session_id=self._durable_approvals.application_session_id,
            created_at=now, expires_at=now + timedelta(seconds=30), interaction_ref=str(uuid4()),
        )
        if self._voice_approval is not None:
            approved = self._voice_approval(request)
            if not approved:
                raise ActionRejected("desktop action was not approved")
            return request
        self._durable_approvals.create_request(request)
        try:
            approved = self._confirm(request)
        except Exception:
            self._durable_approvals.cancel(request.request_id, "user_interruption")
            raise
        if approved is None:
            self._durable_approvals.cancel(request.request_id, "interaction_timeout")
            raise ActionRejected("desktop approval expired or was cancelled")
        self._durable_approvals.record_decision(ApprovalDecision(
            ApprovalDecisionType.APPROVE if approved is True else ApprovalDecisionType.DENY,
            request.request_id, request.interaction_ref, source="trusted_desktop_panel",
        ))
        if approved is not True:
            raise ActionRejected("desktop action was declined")
        return request

    def execute(
        self,
        adapter: TaskLifecycleAdapter,
        context: ActionExecutionContext,
        operation: str,
        params: Mapping[str, Any],
        invoke: Callable[[], ActionInvocationResult],
    ) -> GatewayResult:
        """Execute only after current task, policy and approval checks pass."""
        task = self._validate_context(adapter, context, operation, params)
        classification = self._registry.classify(operation, params)
        if classification == ActionClassification.UNKNOWN:
            raise ActionRejected("action classification is UNKNOWN; execution denied")
        digest = self.request_digest(operation, params)
        level = self._registry.permission_level(operation, params)
        if self._owner_command is not None:
            if not self._owner_command.matches(context, digest):
                raise ActionRejected("desktop authorization does not match this exact request")
            if level == "L3":
                raise ActionRejected("high-risk actions require a separate authorization path")
        action_id, idempotency_key = self._ledger_ids(
            task.task_id, context.step_id, operation, helper=context.internal_helper,
        )
        approval_ref = None
        durable_request = None

        if not self._authorizer.is_authorized(task, context, classification):
            raise ActionRejected("task or user authorization was denied")
        existing = self._store.get_external_action_by_idempotency_key(task.task_id, idempotency_key)
        if existing is not None:
            if existing.request_digest != digest:
                raise IdempotencyConflict("idempotency key already belongs to a different action")
            if existing.action_classification != classification:
                raise IdempotencyConflict("trusted action classification changed for an existing key")
            if existing.status == SideEffectStatus.CONFIRMED:
                value = self._results.get((task.task_id, existing.action_id),
                                          "Action is already confirmed; it was not invoked again.")
                return GatewayResult(existing.action_id, existing.status, value, False, True, existing.result_ref)
            if existing.status == SideEffectStatus.RECONCILED:
                return GatewayResult(
                    existing.action_id, existing.status,
                    "Action was reconciled; it was not invoked again.", False, True, existing.result_ref,
                )
            raise ActionNeedsReconciliation("action has a prior unresolved or non-retryable ledger state")

        direct = self._owner_command is not None and level == "L1"
        if classification != ActionClassification.READ_ONLY and not direct and self._durable_approvals is not None:
            if self._confirm is None and self._voice_approval is None:
                raise ActionRejected("desktop approval prompt is unavailable")
            durable_request = self._request_desktop_approval(context, action_id, operation, classification, digest)
            approval_ref = durable_request.request_id
        elif classification != ActionClassification.READ_ONLY and not direct:
            request = ActionApprovalRequest(task.task_id, operation, digest, digest)
            approval = self._approvals.get_approval(request)
            if approval is None:
                raise ActionRejected("consequential action requires explicit scoped approval")
            if not (
                approval.task_id == task.task_id
                and approval.operation == operation
                and approval.action_digest == digest
                and approval.target_digest == digest
                and approval.expires_at > self._clock()
            ):
                raise ActionRejected("action approval is expired or mismatched")
            approval_ref = approval.approval_ref

        now = self._clock().astimezone(timezone.utc)
        required = classification != ActionClassification.READ_ONLY
        record = ExternalActionRecord(
            action_id=action_id,
            task_id=task.task_id,
            step_id=context.step_id,
            idempotency_key=idempotency_key,
            action_classification=classification,
            status=SideEffectStatus.PREPARED,
            request_digest=digest,
            result_ref=None,
            reconciliation_status="PENDING",
            required=required,
            updated_at=now,
            execution_id=context.execution_id,
            authorization_decision="AUTHORIZED",
            approval_ref=approval_ref,
            created_at=now,
        )
        if durable_request is not None:
            adapter.consume_approval_and_prepare_action(
                durable_request.audit_record(),
                record, application_session_id=self._durable_approvals.application_session_id,
            )
        else:
            adapter.record_external_action(record)
        in_flight = ExternalActionRecord(
            **{**record.__dict__, "status": SideEffectStatus.IN_FLIGHT,
               "updated_at": max(self._clock().astimezone(timezone.utc), now)},
        )
        adapter.record_external_action(in_flight)

        try:
            invocation = invoke()
            if not isinstance(invocation, ActionInvocationResult):
                invocation = ActionInvocationResult(invocation, confirmed=False)
        except Exception as exc:
            self._finish_uncertain(adapter, in_flight, required=required)
            raise ActionExecutionUncertain(
                f"action {action_id} may have run; outcome is not confirmed"
            ) from exc

        if not invocation.confirmed:
            if required:
                self._finish_uncertain(adapter, in_flight, required=True)
                raise ActionExecutionUncertain(
                    f"action {action_id} ran but was not confirmed; reconciliation is required"
                )
            failed = ExternalActionRecord(
                **{**in_flight.__dict__, "status": SideEffectStatus.FAILED,
                   "reconciliation_status": "FAILED",
                   "updated_at": self._clock().astimezone(timezone.utc)},
            )
            adapter.record_external_action(failed)
            raise ActionGatewayError("read-only action did not produce confirmed execution evidence")

        result_ref = invocation.result_ref or f"result:{uuid4()}"
        confirmed = ExternalActionRecord(
            **{**in_flight.__dict__, "status": SideEffectStatus.CONFIRMED,
               "reconciliation_status": "NOT_REQUIRED", "result_ref": result_ref,
               "updated_at": self._clock().astimezone(timezone.utc)},
        )
        try:
            adapter.record_external_action(confirmed)
        except Exception as exc:
            # IN_FLIGHT remains durable and blocks replay even if the
            # confirmation write cannot commit.
            adapter.mark_tracking_uncertain(exc)
            raise ActionExecutionUncertain(
                f"action {action_id} may have completed but confirmation was not persisted"
            ) from exc
        self._results[(task.task_id, action_id)] = invocation.value
        return GatewayResult(action_id, SideEffectStatus.CONFIRMED, invocation.value, True, False, result_ref)

    def _finish_uncertain(self, adapter: TaskLifecycleAdapter, action: ExternalActionRecord, *, required: bool) -> None:
        if not required:
            failed = ExternalActionRecord(
                **{**action.__dict__, "status": SideEffectStatus.FAILED,
                   "reconciliation_status": "FAILED",
                   "updated_at": self._clock().astimezone(timezone.utc)},
            )
            try:
                adapter.record_external_action(failed)
            except Exception as exc:
                adapter.mark_tracking_uncertain(exc)
            return
        unknown = ExternalActionRecord(
            **{**action.__dict__, "status": SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION,
               "reconciliation_status": "PENDING",
               "updated_at": self._clock().astimezone(timezone.utc)},
        )
        try:
            adapter.record_external_action(unknown)
        except Exception as exc:
            adapter.mark_tracking_uncertain(exc)
            log.error("Action outcome could not be persisted; action_id=%s", action.action_id)

    def reconcile(
        self,
        adapter: TaskLifecycleAdapter,
        context: ActionExecutionContext,
        action_id: str,
        *,
        outcome: ReconciliationOutcome,
        evidence_ref: str,
    ) -> ExternalActionRecord:
        """Record explicit evidence; this method never changes task lifecycle state."""
        if not isinstance(outcome, ReconciliationOutcome):
            outcome = ReconciliationOutcome(outcome)
        if not _SAFE_REF.fullmatch(evidence_ref or ""):
            raise ValueError("reconciliation requires an opaque evidence reference")
        task = self._validate_reconciliation_context(adapter, context)
        action = self._store.get_external_action(task.task_id, action_id)
        if action is None or action.status != SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION:
            raise ActionRejected("only an unresolved action can be reconciled")
        if action.execution_id != context.execution_id:
            raise ActionRejected("reconciliation execution does not own the action")
        now = self._clock().astimezone(timezone.utc)
        reconciled = ExternalActionRecord(
            **{**action.__dict__, "status": SideEffectStatus.RECONCILED,
               "reconciliation_status": "RECONCILED", "reconciliation_outcome": outcome.value,
               "reconciliation_evidence_ref": evidence_ref, "reconciled_by": context.owner_id,
               "reconciled_at": now, "updated_at": now},
        )
        adapter.record_external_action(reconciled)
        return reconciled

    def _validate_reconciliation_context(self, adapter, context):
        if adapter.tracking_status != TaskTrackingStatus.TRACKED or adapter.durable_store is not self._store:
            raise ActionRejected("reconciliation requires durable tracking")
        task = self._store.get_task(context.task_id)
        if adapter.task != task or task.version != context.expected_version:
            raise ActionRejected("reconciliation task version is stale")
        if task.lifecycle_state != TaskState.RECONCILIATION_REQUIRED:
            raise ActionRejected("task is not awaiting reconciliation")
        if task.owner_id != context.owner_id or task.fencing_token != context.fencing_token:
            raise ActionRejected("reconciliation owner or fencing token is stale")
        if task.authorization_ref != context.authorization_ref or adapter.execution_id != context.execution_id:
            raise ActionRejected("reconciliation authorization does not match")
        if not self._authorizer.is_authorized(task, context, ActionClassification.UNKNOWN):
            raise ActionRejected("reconciliation authorization was denied")
        return task
