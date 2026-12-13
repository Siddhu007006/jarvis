"""Typed, content-minimal outcomes for the existing plan executor."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4


class ExecutionStatus(str, Enum):
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


class StepExecutionStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class VerificationStatus(str, Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    NOT_RUN = "NOT_RUN"


class ExecutionPhase(str, Enum):
    VALIDATION_STARTED = "VALIDATION_STARTED"
    PLAN_VALIDATED = "PLAN_VALIDATED"
    EXECUTION_STARTED = "EXECUTION_STARTED"
    EXECUTION_FINISHED = "EXECUTION_FINISHED"


@dataclass(frozen=True)
class StepExecutionOutcome:
    """Allow-listed step evidence; raw params and tool result are excluded."""

    step_id: str
    operation: str
    status: StepExecutionStatus
    attempts: int
    verification_passed: bool | None
    failure_code: str | None = None
    duration_seconds: float | None = None


@dataclass(frozen=True)
class ExecutionOutcome:
    """Execution evidence, distinct from task-store or ownership state."""

    status: ExecutionStatus
    summary: str
    steps: tuple[StepExecutionOutcome, ...]
    verification_status: VerificationStatus
    plan_validated: bool | None
    execution_started: bool
    execution_stopped: bool
    cancellation_requested: bool
    failure_code: str | None
    started_at: datetime
    finished_at: datetime
    duration_seconds: float
    execution_id: str = field(default_factory=lambda: str(uuid4()))
    task_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "steps", tuple(self.steps))
        if not isinstance(self.execution_id, str) or not self.execution_id.strip():
            raise ValueError("execution_id must be a non-empty opaque identifier")
        if self.task_id is not None and (not isinstance(self.task_id, str) or not self.task_id.strip()):
            raise ValueError("task_id must be a non-empty opaque identifier when supplied")
        if self.finished_at.tzinfo is None or self.started_at.tzinfo is None:
            raise ValueError("execution outcome timestamps must be timezone-aware")
        object.__setattr__(self, "started_at", self.started_at.astimezone(timezone.utc))
        object.__setattr__(self, "finished_at", self.finished_at.astimezone(timezone.utc))
        if self.duration_seconds < 0:
            raise ValueError("duration_seconds cannot be negative")
        if self.status == ExecutionStatus.SUCCEEDED and self.verification_status != VerificationStatus.PASSED:
            raise ValueError("a successful execution outcome requires passed verification")
        if self.status == ExecutionStatus.SUCCEEDED and not (
            self.plan_validated is True and self.execution_started and self.execution_stopped
        ):
            raise ValueError("a successful execution outcome requires a validated, stopped execution")
        if self.status in {ExecutionStatus.PARTIAL, ExecutionStatus.FAILED} and not (
            self.plan_validated is True and self.execution_started and self.execution_stopped
        ):
            raise ValueError("partial/failed outcomes require completed executor evidence")
        if self.status == ExecutionStatus.CANCELLED and not self.cancellation_requested:
            raise ValueError("cancelled outcome must record a cancellation request")


@dataclass(frozen=True)
class ExecutionSignal:
    """Typed phase signal for the Engine-owned task adapter.

    Its optional outcome includes the existing human-facing summary. The
    structured per-step records omit tool arguments, result text and content.
    """

    phase: ExecutionPhase
    outcome: ExecutionOutcome | None = None
    execution_id: str | None = None
    task_id: str | None = None
