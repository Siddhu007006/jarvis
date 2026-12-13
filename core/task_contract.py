"""Technology-independent task contract and lifecycle transition model.

This module models task intent and progress only. It does not persist tasks,
schedule work, transfer ownership, or enforce fencing tokens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping
from uuid import UUID, uuid4


CONTRACT_VERSION = 1
_SAFE_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


class TaskContractError(ValueError):
    """Invalid task data or lifecycle operation."""


class TaskVersionConflict(TaskContractError):
    """The caller's expected task version is stale."""


class TaskState(str, Enum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    CHECKPOINTING = "CHECKPOINTING"
    CHECKPOINTED = "CHECKPOINTED"
    HANDOFF_PENDING = "HANDOFF_PENDING"
    VERIFYING = "VERIFYING"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
    NEEDS_USER = "NEEDS_USER"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class ExecutionLocation(str, Enum):
    NONE = "NONE"
    LOCAL = "LOCAL"
    CLOUD = "CLOUD"
    HYBRID = "HYBRID"
    DEVICE_BOUND = "DEVICE_BOUND"


class SideEffectStatus(str, Enum):
    PREPARED = "PREPARED"
    IN_FLIGHT = "IN_FLIGHT"
    CONFIRMED = "CONFIRMED"
    UNKNOWN_REQUIRES_RECONCILIATION = "UNKNOWN_REQUIRES_RECONCILIATION"
    RECONCILED = "RECONCILED"
    FAILED = "FAILED"

    @property
    def unresolved(self) -> bool:
        return self in {
            SideEffectStatus.PREPARED,
            SideEffectStatus.IN_FLIGHT,
            SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        }


class ActionClassification(str, Enum):
    """Trusted consequence category for a task step.

    Legacy planner output is deliberately mapped to UNKNOWN until a
    separately maintained operation policy classifies it.
    """

    READ_ONLY = "READ_ONLY"
    DATA_DISCLOSURE = "DATA_DISCLOSURE"
    REVERSIBLE = "REVERSIBLE"
    IRREVERSIBLE = "IRREVERSIBLE"
    LOCAL_MUTATION = "LOCAL_MUTATION"
    EXTERNAL_SIDE_EFFECT = "EXTERNAL_SIDE_EFFECT"
    DEVICE_BOUND = "DEVICE_BOUND"
    UNKNOWN = "UNKNOWN"


class TransitionKind(str, Enum):
    STATE = "STATE"
    CANCELLATION_REQUESTED = "CANCELLATION_REQUESTED"
    PROGRESS_UPDATED = "PROGRESS_UPDATED"
    CHILD_ADDED = "CHILD_ADDED"
    CHECKPOINT_UPDATED = "CHECKPOINT_UPDATED"
    SIDE_EFFECT_UPDATED = "SIDE_EFFECT_UPDATED"


_TERMINAL = {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED, TaskState.REJECTED}
_ALLOWED_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.CREATED: frozenset({TaskState.VALIDATING, TaskState.REJECTED, TaskState.CANCELLED}),
    TaskState.VALIDATING: frozenset({TaskState.READY, TaskState.NEEDS_USER, TaskState.FAILED, TaskState.REJECTED, TaskState.CANCELLED}),
    TaskState.READY: frozenset({
        TaskState.RUNNING, TaskState.CANCELLED, TaskState.FAILED,
        TaskState.NEEDS_USER, TaskState.RECONCILIATION_REQUIRED,
    }),
    TaskState.RUNNING: frozenset({
        TaskState.PAUSE_REQUESTED, TaskState.CHECKPOINTING, TaskState.VERIFYING,
        TaskState.RECONCILIATION_REQUIRED, TaskState.NEEDS_USER, TaskState.FAILED, TaskState.CANCELLED,
    }),
    TaskState.PAUSE_REQUESTED: frozenset({
        TaskState.RUNNING, TaskState.CHECKPOINTING, TaskState.RECONCILIATION_REQUIRED,
        TaskState.NEEDS_USER, TaskState.FAILED, TaskState.CANCELLED,
    }),
    TaskState.CHECKPOINTING: frozenset({
        TaskState.RUNNING, TaskState.CHECKPOINTED,
        TaskState.RECONCILIATION_REQUIRED, TaskState.FAILED, TaskState.CANCELLED,
    }),
    TaskState.CHECKPOINTED: frozenset({
        TaskState.RUNNING, TaskState.HANDOFF_PENDING, TaskState.FAILED, TaskState.CANCELLED,
    }),
    TaskState.HANDOFF_PENDING: frozenset({
        TaskState.RUNNING, TaskState.CHECKPOINTED, TaskState.RECONCILIATION_REQUIRED,
        TaskState.FAILED, TaskState.CANCELLED,
    }),
    TaskState.VERIFYING: frozenset({
        TaskState.SUCCEEDED, TaskState.FAILED, TaskState.RECONCILIATION_REQUIRED,
        TaskState.NEEDS_USER, TaskState.CANCELLED,
    }),
    TaskState.RECONCILIATION_REQUIRED: frozenset({
        TaskState.RUNNING, TaskState.VERIFYING, TaskState.NEEDS_USER, TaskState.FAILED, TaskState.CANCELLED,
    }),
    TaskState.NEEDS_USER: frozenset({
        TaskState.READY, TaskState.RUNNING, TaskState.FAILED, TaskState.CANCELLED,
    }),
}


def _safe_code(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _SAFE_CODE.fullmatch(value):
        raise TaskContractError(f"{field_name} must be a short opaque identifier")
    return value


def _task_id(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise TaskContractError(f"{field_name} must be a UUID")
    try:
        return str(UUID(value))
    except (ValueError, AttributeError) as exc:
        raise TaskContractError(f"{field_name} must be a UUID") from exc


def _utc_datetime(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise TaskContractError(f"{field_name} must be timezone-aware")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ArtifactRef:
    """Reference metadata only; artifact content and local paths are excluded."""

    artifact_id: str
    role: str
    content_sha256: str | None = None

    def __post_init__(self) -> None:
        _safe_code(self.artifact_id, "artifact_id")
        _safe_code(self.role, "artifact role")
        if self.content_sha256 is not None and not _SHA256.fullmatch(self.content_sha256):
            raise TaskContractError("content_sha256 must be a 64-character hex digest")


@dataclass(frozen=True)
class ResourceRequirement:
    workload_type: str
    model_id: str | None = None
    estimated_peak_memory_bytes: int | None = None
    characterized: bool = False

    def __post_init__(self) -> None:
        _safe_code(self.workload_type, "workload_type")
        if self.model_id is not None:
            _safe_code(self.model_id, "model_id")
        if self.estimated_peak_memory_bytes is not None and self.estimated_peak_memory_bytes <= 0:
            raise TaskContractError("estimated peak memory must be positive when supplied")
        if self.characterized and self.estimated_peak_memory_bytes is None:
            raise TaskContractError("characterized requirements need an estimated peak memory value")


@dataclass(frozen=True)
class VerificationRequirement:
    requirement_id: str
    required: bool = True

    def __post_init__(self) -> None:
        _safe_code(self.requirement_id, "verification requirement id")


@dataclass(frozen=True)
class TaskStep:
    """Safe plan metadata; descriptions and parameter values are omitted."""

    step_id: str
    operation: str
    dependency_step_ids: tuple[str, ...] = ()
    action_classification: ActionClassification = ActionClassification.UNKNOWN
    idempotent: bool | None = None
    cloud_portable: bool = False
    unattended_retry_allowed: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "dependency_step_ids", tuple(self.dependency_step_ids))
        _safe_code(self.step_id, "step_id")
        _safe_code(self.operation, "operation")
        if not isinstance(self.action_classification, ActionClassification):
            try:
                object.__setattr__(self, "action_classification", ActionClassification(self.action_classification))
            except (TypeError, ValueError) as exc:
                raise TaskContractError("invalid action classification") from exc
        if self.idempotent is not None and not isinstance(self.idempotent, bool):
            raise TaskContractError("idempotent must be true, false or unknown")
        if not isinstance(self.cloud_portable, bool) or not isinstance(self.unattended_retry_allowed, bool):
            raise TaskContractError("step eligibility flags must be booleans")
        if self.action_classification != ActionClassification.READ_ONLY and (
            self.cloud_portable or self.unattended_retry_allowed
        ):
            raise TaskContractError("only explicitly classified read-only actions may be portable or retried")
        if self.unattended_retry_allowed and self.idempotent is not True:
            raise TaskContractError("unattended retry requires an explicitly idempotent action")
        if len(set(self.dependency_step_ids)) != len(self.dependency_step_ids):
            raise TaskContractError("step dependencies must be unique")
        for dependency in self.dependency_step_ids:
            _safe_code(dependency, "dependency_step_id")
        if self.step_id in self.dependency_step_ids:
            raise TaskContractError("a step cannot depend on itself")


@dataclass(frozen=True)
class TaskProgress:
    completed_steps: int = 0
    total_steps: int = 0
    current_step_id: str | None = None

    def __post_init__(self) -> None:
        if (isinstance(self.completed_steps, bool) or not isinstance(self.completed_steps, int)
                or isinstance(self.total_steps, bool) or not isinstance(self.total_steps, int)):
            raise TaskContractError("progress counts must be integers")
        if self.completed_steps < 0 or self.total_steps < 0:
            raise TaskContractError("progress counts cannot be negative")
        if self.completed_steps > self.total_steps:
            raise TaskContractError("completed_steps cannot exceed total_steps")
        if self.current_step_id is not None:
            _safe_code(self.current_step_id, "current_step_id")


@dataclass(frozen=True)
class ExternalActionCondition:
    action_id: str
    status: SideEffectStatus
    required: bool = True
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        _safe_code(self.action_id, "action_id")
        if not isinstance(self.status, SideEffectStatus):
            object.__setattr__(self, "status", SideEffectStatus(self.status))
        if self.idempotency_key is not None:
            _safe_code(self.idempotency_key, "idempotency_key")


@dataclass(frozen=True)
class TaskTransition:
    kind: TransitionKind
    from_state: TaskState
    to_state: TaskState
    reason_code: str
    occurred_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.kind, TransitionKind):
            object.__setattr__(self, "kind", TransitionKind(self.kind))
        if not isinstance(self.from_state, TaskState):
            object.__setattr__(self, "from_state", TaskState(self.from_state))
        if not isinstance(self.to_state, TaskState):
            object.__setattr__(self, "to_state", TaskState(self.to_state))
        _safe_code(self.reason_code, "reason_code")
        object.__setattr__(self, "occurred_at", _utc_datetime(self.occurred_at, "occurred_at"))


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    version: int = 0
    parent_task_id: str | None = None
    child_task_ids: tuple[str, ...] = ()
    attempt_id: str = field(default_factory=lambda: str(uuid4()))
    lifecycle_state: TaskState = TaskState.CREATED
    execution_location: ExecutionLocation = ExecutionLocation.NONE
    owner_id: str | None = None
    fencing_token: int = 0
    progress: TaskProgress = TaskProgress()
    steps: tuple[TaskStep, ...] = ()
    dependency_task_ids: tuple[str, ...] = ()
    cancellation_requested: bool = False
    cancellation_reason_code: str | None = None
    cancellation_requested_at: datetime | None = None
    input_artifacts: tuple[ArtifactRef, ...] = ()
    output_artifacts: tuple[ArtifactRef, ...] = ()
    resource_requirements: tuple[ResourceRequirement, ...] = ()
    privacy_policy_ref: str | None = None
    authorization_ref: str | None = None
    checkpoint_ref: ArtifactRef | None = None
    verification_requirements: tuple[VerificationRequirement, ...] = ()
    external_actions: tuple[ExternalActionCondition, ...] = ()
    transitions: tuple[TaskTransition, ...] = ()
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    contract_version: int = CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", _task_id(self.task_id, "task_id"))
        if self.parent_task_id is not None:
            parent = _task_id(self.parent_task_id, "parent_task_id")
            if parent == self.task_id:
                raise TaskContractError("a task cannot be its own parent")
            object.__setattr__(self, "parent_task_id", parent)
        object.__setattr__(self, "attempt_id", _task_id(self.attempt_id, "attempt_id"))
        if self.version < 0 or self.fencing_token < 0:
            raise TaskContractError("version and fencing_token cannot be negative")
        if (isinstance(self.version, bool) or not isinstance(self.version, int)
                or isinstance(self.fencing_token, bool) or not isinstance(self.fencing_token, int)):
            raise TaskContractError("version and fencing_token must be integers")
        if self.contract_version != CONTRACT_VERSION:
            raise TaskContractError(f"unsupported task contract version: {self.contract_version}")
        for name in ("lifecycle_state",):
            value = getattr(self, name)
            if not isinstance(value, TaskState):
                object.__setattr__(self, name, TaskState(value))
        if not isinstance(self.execution_location, ExecutionLocation):
            object.__setattr__(self, "execution_location", ExecutionLocation(self.execution_location))
        if not isinstance(self.progress, TaskProgress):
            raise TaskContractError("progress must be a TaskProgress value")
        if not isinstance(self.cancellation_requested, bool):
            raise TaskContractError("cancellation_requested must be boolean")
        if self.owner_id is not None:
            _safe_code(self.owner_id, "owner_id")
        children = tuple(_task_id(item, "child_task_id") for item in self.child_task_ids)
        dependencies = tuple(_task_id(item, "dependency_task_id") for item in self.dependency_task_ids)
        if len(set(children)) != len(children) or self.task_id in children:
            raise TaskContractError("child task ids must be unique and cannot include this task")
        if len(set(dependencies)) != len(dependencies) or self.task_id in dependencies:
            raise TaskContractError("dependency task ids must be unique and cannot include this task")
        object.__setattr__(self, "child_task_ids", children)
        object.__setattr__(self, "dependency_task_ids", dependencies)
        typed_fields = (
            ("steps", TaskStep),
            ("input_artifacts", ArtifactRef),
            ("output_artifacts", ArtifactRef),
            ("resource_requirements", ResourceRequirement),
            ("verification_requirements", VerificationRequirement),
            ("external_actions", ExternalActionCondition),
            ("transitions", TaskTransition),
        )
        for field_name, expected_type in typed_fields:
            values = tuple(getattr(self, field_name))
            if any(not isinstance(item, expected_type) for item in values):
                raise TaskContractError(f"{field_name} must contain {expected_type.__name__} values")
            object.__setattr__(self, field_name, values)
        if self.checkpoint_ref is not None and not isinstance(self.checkpoint_ref, ArtifactRef):
            raise TaskContractError("checkpoint_ref must be an ArtifactRef")
        if self.progress.total_steps != len(self.steps):
            raise TaskContractError("progress total must match the task's declared steps")
        step_ids = tuple(step.step_id for step in self.steps)
        if len(set(step_ids)) != len(step_ids):
            raise TaskContractError("step ids must be unique")
        known_steps = set(step_ids)
        if any(dependency not in known_steps for step in self.steps for dependency in step.dependency_step_ids):
            raise TaskContractError("step dependency refers to an unknown step")
        dependencies_by_step = {step.step_id: set(step.dependency_step_ids) for step in self.steps}
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(step_id: str) -> None:
            if step_id in visiting:
                raise TaskContractError("step dependencies cannot contain a cycle")
            if step_id in visited:
                return
            visiting.add(step_id)
            for dependency in dependencies_by_step[step_id]:
                visit(dependency)
            visiting.remove(step_id)
            visited.add(step_id)

        for step_id in dependencies_by_step:
            visit(step_id)
        action_ids = tuple(action.action_id for action in self.external_actions)
        if len(set(action_ids)) != len(action_ids):
            raise TaskContractError("external action ids must be unique")
        if self.parent_task_id and self.parent_task_id in children:
            raise TaskContractError("parent task cannot also be a child")
        if self.privacy_policy_ref is not None:
            _safe_code(self.privacy_policy_ref, "privacy_policy_ref")
        if self.authorization_ref is not None:
            _safe_code(self.authorization_ref, "authorization_ref")
        if self.cancellation_reason_code is not None:
            _safe_code(self.cancellation_reason_code, "cancellation_reason_code")
        if self.cancellation_requested_at is not None:
            object.__setattr__(self, "cancellation_requested_at", _utc_datetime(self.cancellation_requested_at, "cancellation_requested_at"))
        object.__setattr__(self, "created_at", _utc_datetime(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _utc_datetime(self.updated_at, "updated_at"))
        if self.updated_at < self.created_at:
            raise TaskContractError("updated_at cannot precede created_at")

    @classmethod
    def create(
        cls,
        *,
        task_id: str | None = None,
        attempt_id: str | None = None,
        parent_task_id: str | None = None,
        execution_location: ExecutionLocation = ExecutionLocation.NONE,
        owner_id: str | None = None,
        fencing_token: int = 0,
        steps: tuple[TaskStep, ...] = (),
        dependency_task_ids: tuple[str, ...] = (),
        resource_requirements: tuple[ResourceRequirement, ...] = (),
        privacy_policy_ref: str | None = None,
        authorization_ref: str | None = None,
        verification_requirements: tuple[VerificationRequirement, ...] = (),
        input_artifacts: tuple[ArtifactRef, ...] = (),
        output_artifacts: tuple[ArtifactRef, ...] = (),
        now: datetime | None = None,
    ) -> "TaskRecord":
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        return cls(
            task_id=str(UUID(task_id)) if task_id else str(uuid4()),
            attempt_id=str(UUID(attempt_id)) if attempt_id else str(uuid4()),
            parent_task_id=parent_task_id,
            execution_location=execution_location,
            owner_id=owner_id,
            fencing_token=fencing_token,
            steps=tuple(steps),
            dependency_task_ids=tuple(dependency_task_ids),
            resource_requirements=tuple(resource_requirements),
            privacy_policy_ref=privacy_policy_ref,
            authorization_ref=authorization_ref,
            verification_requirements=tuple(verification_requirements),
            input_artifacts=tuple(input_artifacts),
            output_artifacts=tuple(output_artifacts),
            progress=TaskProgress(total_steps=len(steps)),
            created_at=timestamp,
            updated_at=timestamp,
        )

    @classmethod
    def from_legacy_plan(cls, plan: Mapping[str, Any], **kwargs: Any) -> "TaskRecord":
        """Create safe task metadata from a legacy planner result.

        Only step numbers, tool names and step dependency numbers are copied.
        Goal text, descriptions and parameter values are intentionally omitted.
        """
        if not isinstance(plan, Mapping) or not isinstance(plan.get("steps"), list):
            raise TaskContractError("legacy plan must contain a steps list")
        # Existing plan validation truncates to eight executable steps.
        rows = plan["steps"][:8]
        step_ids: list[str] = []
        for index, row in enumerate(rows, 1):
            if not isinstance(row, Mapping):
                raise TaskContractError(f"legacy plan step {index} must be an object")
            raw_id = row.get("step", index)
            step_id = str(raw_id)
            _safe_code(step_id, "legacy step id")
            step_ids.append(step_id)
        steps: list[TaskStep] = []
        for index, (row, step_id) in enumerate(zip(rows, step_ids), 1):
            tool = row.get("tool")
            _safe_code(tool, "legacy step tool")
            # The current ExecutionGraph.from_plan() executes linear edges and
            # does not consume a planner-level depends_on field.
            dependencies = (step_ids[index - 2],) if index > 1 else ()
            # Planner-supplied metadata cannot grant portability or retry
            # eligibility. Legacy operations remain unclassified by default.
            steps.append(TaskStep(
                step_id,
                tool,
                dependencies,
                action_classification=ActionClassification.UNKNOWN,
            ))
        known = set(step_ids)
        for step in steps:
            if any(dep not in known for dep in step.dependency_step_ids):
                raise TaskContractError(f"step {step.step_id} refers to an unknown dependency")
        return cls.create(steps=tuple(steps), **kwargs)

    @property
    def has_unresolved_required_side_effects(self) -> bool:
        return any(action.required and action.status.unresolved for action in self.external_actions)

    @property
    def cloud_migration_eligible(self) -> bool:
        """Fail-closed future policy gate; no cloud migration is implemented here."""
        return bool(self.steps) and bool(self.authorization_ref) and bool(self.privacy_policy_ref) and not (
            self.has_unresolved_required_side_effects
        ) and all(
            step.action_classification == ActionClassification.READ_ONLY and step.cloud_portable
            for step in self.steps
        )

    @property
    def unattended_retry_eligible(self) -> bool:
        """Gate for replaying a whole task without a fresh user request.

        This does not control the active ExecutionGraph's same-run recovery
        attempts; those remain part of the existing execution behavior.
        """
        return bool(self.steps) and not self.has_unresolved_required_side_effects and all(
            step.action_classification == ActionClassification.READ_ONLY
            and step.idempotent is True
            and step.unattended_retry_allowed
            for step in self.steps
        )

    def _check_version(self, expected_version: int) -> None:
        if expected_version != self.version:
            raise TaskVersionConflict(
                f"expected task version {expected_version}, current version is {self.version}"
            )

    def _updated(self, *, now: datetime, transition: TaskTransition, **changes: Any) -> "TaskRecord":
        timestamp = _utc_datetime(now, "now")
        if timestamp < self.updated_at:
            raise TaskContractError("mutation timestamp cannot precede updated_at")
        return replace(
            self,
            version=self.version + 1,
            updated_at=timestamp,
            transitions=self.transitions + (transition,),
            **changes,
        )

    def transition_to(
        self,
        target: TaskState,
        *,
        expected_version: int,
        reason_code: str,
        now: datetime | None = None,
    ) -> "TaskRecord":
        self._check_version(expected_version)
        if not isinstance(target, TaskState):
            target = TaskState(target)
        _safe_code(reason_code, "reason_code")
        if self.lifecycle_state in _TERMINAL:
            raise TaskContractError(f"terminal task state {self.lifecycle_state.value} cannot transition")
        if target == TaskState.CANCELLED:
            raise TaskContractError("use complete_cancellation after confirmed safe stop")
        if self.cancellation_requested and target in {
            TaskState.VALIDATING, TaskState.READY, TaskState.RUNNING,
            TaskState.HANDOFF_PENDING, TaskState.VERIFYING, TaskState.SUCCEEDED,
        }:
            raise TaskContractError("a cancellation-requested task cannot advance or hand off execution")
        if target not in _ALLOWED_TRANSITIONS.get(self.lifecycle_state, frozenset()):
            raise TaskContractError(
                f"invalid task transition: {self.lifecycle_state.value} -> {target.value}"
            )
        if target == TaskState.SUCCEEDED and self.has_unresolved_required_side_effects:
            raise TaskContractError("task cannot succeed while a required external action is unresolved")
        if (self.lifecycle_state == TaskState.RECONCILIATION_REQUIRED
                and self.has_unresolved_required_side_effects
                and target in {TaskState.RUNNING, TaskState.VERIFYING}):
            raise TaskContractError("resolve required external actions before resuming task execution")
        if target in {TaskState.FAILED, TaskState.CANCELLED} and self.has_unresolved_required_side_effects:
            raise TaskContractError("resolve required external actions before finalizing the task")
        if target == TaskState.RECONCILIATION_REQUIRED and not self.has_unresolved_required_side_effects:
            raise TaskContractError("reconciliation state requires an unresolved required external action")
        if target == TaskState.SUCCEEDED and self.lifecycle_state != TaskState.VERIFYING:
            raise TaskContractError("tasks must be verified before success")
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        transition = TaskTransition(TransitionKind.STATE, self.lifecycle_state, target, reason_code, timestamp)
        return self._updated(now=timestamp, transition=transition, lifecycle_state=target)

    def request_cancellation(
        self, *, expected_version: int, reason_code: str, now: datetime | None = None
    ) -> "TaskRecord":
        self._check_version(expected_version)
        _safe_code(reason_code, "reason_code")
        if self.lifecycle_state in _TERMINAL:
            raise TaskContractError("cannot request cancellation for a terminal task")
        if self.cancellation_requested:
            return self
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        transition = TaskTransition(
            TransitionKind.CANCELLATION_REQUESTED,
            self.lifecycle_state,
            self.lifecycle_state,
            reason_code,
            timestamp,
        )
        return self._updated(
            now=timestamp,
            transition=transition,
            cancellation_requested=True,
            cancellation_reason_code=reason_code,
            cancellation_requested_at=timestamp,
        )

    def complete_cancellation(
        self,
        *,
        expected_version: int,
        execution_stopped: bool,
        reason_code: str = "cancelled_safely",
        now: datetime | None = None,
    ) -> "TaskRecord":
        if not self.cancellation_requested:
            raise TaskContractError("cancellation must be requested before it is completed")
        if not execution_stopped:
            raise TaskContractError("cannot mark cancelled before execution is confirmed stopped")
        if self.has_unresolved_required_side_effects:
            raise TaskContractError("reconcile required external actions before cancellation completes")
        self._check_version(expected_version)
        _safe_code(reason_code, "reason_code")
        if TaskState.CANCELLED not in _ALLOWED_TRANSITIONS.get(self.lifecycle_state, frozenset()):
            raise TaskContractError(f"task cannot be cancelled from {self.lifecycle_state.value}")
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        transition = TaskTransition(
            TransitionKind.STATE, self.lifecycle_state, TaskState.CANCELLED,
            reason_code, timestamp,
        )
        return self._updated(now=timestamp, transition=transition, lifecycle_state=TaskState.CANCELLED)

    def update_progress(
        self,
        progress: TaskProgress,
        *,
        expected_version: int,
        reason_code: str = "progress_updated",
        now: datetime | None = None,
    ) -> "TaskRecord":
        self._check_version(expected_version)
        if self.lifecycle_state in _TERMINAL:
            raise TaskContractError("cannot update progress for a terminal task")
        if progress.total_steps != len(self.steps):
            raise TaskContractError("progress total must match the task's declared steps")
        _safe_code(reason_code, "reason_code")
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        event = TaskTransition(TransitionKind.PROGRESS_UPDATED, self.lifecycle_state, self.lifecycle_state, reason_code, timestamp)
        return self._updated(now=timestamp, transition=event, progress=progress)

    def add_child(
        self, child_task_id: str, *, expected_version: int, reason_code: str = "child_added", now: datetime | None = None
    ) -> "TaskRecord":
        self._check_version(expected_version)
        child_id = _task_id(child_task_id, "child_task_id")
        if child_id == self.task_id or child_id in self.child_task_ids:
            raise TaskContractError("child task must be distinct and not already linked")
        _safe_code(reason_code, "reason_code")
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        event = TaskTransition(TransitionKind.CHILD_ADDED, self.lifecycle_state, self.lifecycle_state, reason_code, timestamp)
        return self._updated(now=timestamp, transition=event, child_task_ids=self.child_task_ids + (child_id,))

    def with_checkpoint(
        self, checkpoint: ArtifactRef, *, expected_version: int, reason_code: str = "checkpoint_updated", now: datetime | None = None
    ) -> "TaskRecord":
        self._check_version(expected_version)
        _safe_code(reason_code, "reason_code")
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        event = TaskTransition(TransitionKind.CHECKPOINT_UPDATED, self.lifecycle_state, self.lifecycle_state, reason_code, timestamp)
        return self._updated(now=timestamp, transition=event, checkpoint_ref=checkpoint)

    def record_side_effect(
        self,
        action: ExternalActionCondition,
        *,
        expected_version: int,
        reason_code: str = "side_effect_status_updated",
        now: datetime | None = None,
    ) -> "TaskRecord":
        self._check_version(expected_version)
        _safe_code(reason_code, "reason_code")
        actions = list(self.external_actions)
        for index, existing in enumerate(actions):
            if existing.action_id == action.action_id:
                actions[index] = action
                break
        else:
            actions.append(action)
        timestamp = _utc_datetime(now or datetime.now(timezone.utc), "now")
        event = TaskTransition(TransitionKind.SIDE_EFFECT_UPDATED, self.lifecycle_state, self.lifecycle_state, reason_code, timestamp)
        return self._updated(now=timestamp, transition=event, external_actions=tuple(actions))

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-compatible contract metadata; no user content is included."""
        return {
            "contract_version": self.contract_version,
            "task_id": self.task_id,
            "version": self.version,
            "parent_task_id": self.parent_task_id,
            "child_task_ids": list(self.child_task_ids),
            "attempt_id": self.attempt_id,
            "lifecycle_state": self.lifecycle_state.value,
            "execution_location": self.execution_location.value,
            "owner_id": self.owner_id,
            "fencing_token": self.fencing_token,
            "progress": {
                "completed_steps": self.progress.completed_steps,
                "total_steps": self.progress.total_steps,
                "current_step_id": self.progress.current_step_id,
            },
            "steps": [
                {"step_id": step.step_id, "operation": step.operation,
                 "dependency_step_ids": list(step.dependency_step_ids),
                 "action_classification": step.action_classification.value,
                 "idempotent": step.idempotent,
                 "cloud_portable": step.cloud_portable,
                 "unattended_retry_allowed": step.unattended_retry_allowed}
                for step in self.steps
            ],
            "dependency_task_ids": list(self.dependency_task_ids),
            "cancellation_requested": self.cancellation_requested,
            "cancellation_reason_code": self.cancellation_reason_code,
            "cancellation_requested_at": _iso(self.cancellation_requested_at),
            "input_artifacts": [_artifact_to_dict(value) for value in self.input_artifacts],
            "output_artifacts": [_artifact_to_dict(value) for value in self.output_artifacts],
            "resource_requirements": [
                {"workload_type": value.workload_type, "model_id": value.model_id,
                 "estimated_peak_memory_bytes": value.estimated_peak_memory_bytes,
                 "characterized": value.characterized}
                for value in self.resource_requirements
            ],
            "privacy_policy_ref": self.privacy_policy_ref,
            "authorization_ref": self.authorization_ref,
            "checkpoint_ref": _artifact_to_dict(self.checkpoint_ref) if self.checkpoint_ref else None,
            "verification_requirements": [
                {"requirement_id": value.requirement_id, "required": value.required}
                for value in self.verification_requirements
            ],
            "external_actions": [
                {"action_id": value.action_id, "status": value.status.value,
                 "required": value.required, "idempotency_key": value.idempotency_key}
                for value in self.external_actions
            ],
            "transitions": [
                {"kind": value.kind.value, "from_state": value.from_state.value,
                 "to_state": value.to_state.value, "reason_code": value.reason_code,
                 "occurred_at": _iso(value.occurred_at)}
                for value in self.transitions
            ],
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "TaskRecord":
        if not isinstance(value, Mapping):
            raise TaskContractError("task record must be an object")
        try:
            progress_data = value["progress"]
            record = cls(
                contract_version=int(value["contract_version"]),
                task_id=value["task_id"], version=int(value["version"]),
                parent_task_id=value.get("parent_task_id"),
                child_task_ids=tuple(value.get("child_task_ids", ())),
                attempt_id=value["attempt_id"],
                lifecycle_state=TaskState(value["lifecycle_state"]),
                execution_location=ExecutionLocation(value["execution_location"]),
                owner_id=value.get("owner_id"), fencing_token=int(value["fencing_token"]),
                progress=TaskProgress(**progress_data),
                steps=tuple(TaskStep(
                    step_id=row["step_id"], operation=row["operation"],
                    dependency_step_ids=tuple(row.get("dependency_step_ids", ())),
                    action_classification=ActionClassification(
                        row.get("action_classification", ActionClassification.UNKNOWN.value)
                    ),
                    idempotent=row.get("idempotent"),
                    cloud_portable=row.get("cloud_portable", False),
                    unattended_retry_allowed=row.get("unattended_retry_allowed", False),
                ) for row in value.get("steps", ())),
                dependency_task_ids=tuple(value.get("dependency_task_ids", ())),
                cancellation_requested=bool(value.get("cancellation_requested", False)),
                cancellation_reason_code=value.get("cancellation_reason_code"),
                cancellation_requested_at=_parse_datetime(value.get("cancellation_requested_at")),
                input_artifacts=tuple(_artifact_from_dict(row) for row in value.get("input_artifacts", ())),
                output_artifacts=tuple(_artifact_from_dict(row) for row in value.get("output_artifacts", ())),
                resource_requirements=tuple(ResourceRequirement(**row) for row in value.get("resource_requirements", ())),
                privacy_policy_ref=value.get("privacy_policy_ref"),
                authorization_ref=value.get("authorization_ref"),
                checkpoint_ref=_artifact_from_dict(value["checkpoint_ref"]) if value.get("checkpoint_ref") else None,
                verification_requirements=tuple(VerificationRequirement(**row) for row in value.get("verification_requirements", ())),
                external_actions=tuple(ExternalActionCondition(**row) for row in value.get("external_actions", ())),
                transitions=tuple(TaskTransition(
                    kind=TransitionKind(row["kind"]), from_state=TaskState(row["from_state"]),
                    to_state=TaskState(row["to_state"]), reason_code=row["reason_code"],
                    occurred_at=_parse_datetime(row["occurred_at"]),
                ) for row in value.get("transitions", ())),
                created_at=_parse_datetime(value["created_at"]),
                updated_at=_parse_datetime(value["updated_at"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, TaskContractError):
                raise
            raise TaskContractError(f"invalid serialized task record: {exc}") from exc
        return record


def _iso(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value is not None else None


def _parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TaskContractError("serialized timestamp must be a string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TaskContractError("serialized timestamp is invalid") from exc
    return _utc_datetime(parsed, "timestamp")


def _artifact_to_dict(value: ArtifactRef | None) -> dict[str, Any] | None:
    if value is None:
        return None
    return {
        "artifact_id": value.artifact_id,
        "role": value.role,
        "content_sha256": value.content_sha256,
    }


def _artifact_from_dict(value: Mapping[str, Any]) -> ArtifactRef:
    if not isinstance(value, Mapping):
        raise TaskContractError("serialized artifact reference must be an object")
    return ArtifactRef(
        artifact_id=value["artifact_id"], role=value["role"],
        content_sha256=value.get("content_sha256"),
    )
