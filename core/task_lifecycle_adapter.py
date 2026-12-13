"""Bridge typed executor signals into the task contract and optional store.

The adapter remains the lifecycle authority. The executor reports evidence;
the store persists adapter-approved candidates and does not choose transitions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Callable
from uuid import uuid4

from core.execution_outcome import (
    ExecutionOutcome,
    ExecutionPhase,
    ExecutionSignal,
    ExecutionStatus,
    StepExecutionStatus,
    VerificationStatus,
)
from core.task_contract import TaskProgress, TaskRecord, TaskState
from core.task_store import ExternalActionRecord, TaskStore


class TaskLifecycleAdapter:
    def __init__(
        self,
        task: TaskRecord,
        *,
        clock: Callable[[], datetime] | None = None,
        store: TaskStore | None = None,
        execution_id: str | None = None,
        persist_initial: bool = True,
    ):
        self.task = task
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._store = store
        self.execution_id = execution_id
        self._execution_started_at: datetime | None = None
        self._persistence_error: Exception | None = None
        if self._store is not None and persist_initial:
            try:
                self.task = self._store.create_task(self.task)
            except Exception as exc:
                self._persistence_error = exc
                raise

    @classmethod
    def restore(
        cls,
        store: TaskStore,
        task_id: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> "TaskLifecycleAdapter":
        """Load a validated task snapshot without resuming its former worker."""
        return cls(store.get_task(task_id), clock=clock, store=store, persist_initial=False)

    @property
    def tracking_status(self) -> "TaskTrackingStatus":
        if self._persistence_error is not None:
            return TaskTrackingStatus.PERSISTENCE_UNCERTAIN
        if self._store is None:
            return TaskTrackingStatus.IN_MEMORY_ONLY
        return TaskTrackingStatus.TRACKED

    @property
    def persistence_error(self) -> Exception | None:
        return self._persistence_error

    @property
    def durable_store(self) -> TaskStore | None:
        return self._store

    def mark_tracking_uncertain(self, error: Exception) -> None:
        """Prevent a lifecycle callback failure from being reported as durable success."""
        if self._persistence_error is None:
            self._persistence_error = error

    def record_external_action(self, action: ExternalActionRecord) -> TaskRecord:
        """Persist an action-ledger transition and adopt its new task version.

        The adapter remains the in-process lifecycle authority while the store
        provides the durable compare-and-swap boundary.
        """
        if self._store is None:
            raise RuntimeError("external actions require durable task tracking")
        try:
            self.task = self._store.record_external_action(
                action, expected_version=self.task.version,
            )
        except Exception as exc:
            self.mark_tracking_uncertain(exc)
            raise
        return self.task

    def consume_approval_and_prepare_action(
        self, approval, action: ExternalActionRecord, *, application_session_id: str,
    ) -> TaskRecord:
        """Atomically consume approval and persist PREPARED in the task store."""
        if self._store is None:
            raise RuntimeError("approval consumption requires durable task tracking")
        try:
            self.task = self._store.consume_approval_and_prepare_action(
                approval, action, now=datetime.now(timezone.utc),
                expected_task_version=self.task.version, active_session_id=application_session_id,
            )
        except Exception as exc:
            self.mark_tracking_uncertain(exc)
            raise
        return self.task

    def on_execution_signal(self, signal: ExecutionSignal) -> None:
        if signal.task_id and signal.task_id != self.task.task_id:
            raise ValueError("execution signal task ID does not match task record")
        if signal.execution_id:
            if self.execution_id is None:
                self.execution_id = signal.execution_id
            elif signal.execution_id != self.execution_id:
                raise ValueError("execution signal ID does not match active execution")

        if signal.phase == ExecutionPhase.VALIDATION_STARTED:
            if self.task.lifecycle_state == TaskState.CREATED:
                self._transition(TaskState.VALIDATING, "validation_started")
            return

        if signal.phase == ExecutionPhase.PLAN_VALIDATED:
            if self.task.lifecycle_state == TaskState.VALIDATING:
                self._transition(TaskState.READY, "plan_validated")
            return

        if signal.phase == ExecutionPhase.EXECUTION_STARTED:
            self._execution_started_at = self._clock()
            if self.task.lifecycle_state == TaskState.READY:
                self._transition(
                    TaskState.RUNNING,
                    "execution_started",
                    begin_execution=True,
                )
            return

        if signal.phase == ExecutionPhase.EXECUTION_FINISHED:
            if signal.outcome is None:
                raise ValueError("execution-finished signal requires an outcome")
            self._apply_and_commit_outcome(signal.outcome)

    def _commit_candidate(
        self,
        candidate: TaskRecord,
        *,
        expected_version: int,
        begin_execution: bool = False,
        outcome: ExecutionOutcome | None = None,
    ) -> None:
        if self._store is None:
            self.task = candidate
            return
        try:
            if outcome is not None:
                self._store.finish_execution(
                    candidate,
                    expected_version=expected_version,
                    outcome=outcome,
                    attempt_id=self.task.attempt_id,
                )
            elif begin_execution:
                if not self.execution_id:
                    raise ValueError("durable execution requires an execution ID")
                self._store.begin_execution(
                    candidate,
                    expected_version=expected_version,
                    execution_id=self.execution_id,
                    attempt_id=self.task.attempt_id,
                    started_at=self._execution_started_at or self._clock(),
                )
            else:
                self._store.update_task(candidate, expected_version=expected_version)
        except Exception as exc:
            self._persistence_error = exc
            raise
        self.task = candidate

    def _transition(
        self,
        target: TaskState,
        reason: str,
        *,
        begin_execution: bool = False,
    ) -> None:
        previous = self.task
        candidate = previous.transition_to(
            target,
            expected_version=previous.version,
            reason_code=reason,
            now=max(self._clock(), previous.updated_at),
        )
        self._commit_candidate(
            candidate,
            expected_version=previous.version,
            begin_execution=begin_execution,
        )

    def _apply_and_commit_outcome(self, outcome: ExecutionOutcome) -> None:
        if outcome.task_id is not None and outcome.task_id != self.task.task_id:
            raise ValueError("execution outcome task ID does not match task record")
        if self.execution_id is None:
            self.execution_id = outcome.execution_id
        if outcome.execution_id != self.execution_id:
            raise ValueError("execution outcome ID does not match active execution")

        if self._store is None:
            self._apply_outcome(outcome)
            return

        previous = self.task
        candidate_adapter = TaskLifecycleAdapter(previous, clock=self._clock)
        candidate_adapter._apply_outcome(outcome)
        self._commit_candidate(
            candidate_adapter.task,
            expected_version=previous.version,
            outcome=outcome,
        )

    def _apply_outcome(self, outcome: ExecutionOutcome) -> None:
        if outcome.plan_validated is False:
            if self.task.lifecycle_state == TaskState.CREATED:
                self._transition(TaskState.VALIDATING, "validation_started")
            if self.task.lifecycle_state == TaskState.VALIDATING:
                self._transition(TaskState.REJECTED, "plan_rejected")
            return

        if self.task.lifecycle_state == TaskState.CREATED:
            self._transition(TaskState.VALIDATING, "validation_started")
        if self.task.lifecycle_state == TaskState.VALIDATING:
            self._transition(TaskState.READY, "plan_validated")
        if self.task.lifecycle_state == TaskState.READY and outcome.execution_started:
            self._transition(TaskState.RUNNING, "execution_started")

        self._record_progress(outcome)
        unresolved_actions = self.task.has_unresolved_required_side_effects

        if outcome.status == ExecutionStatus.SUCCEEDED:
            if self.task.lifecycle_state == TaskState.RUNNING:
                self._transition(TaskState.VERIFYING, "execution_steps_verified")
            if unresolved_actions:
                self._transition(TaskState.RECONCILIATION_REQUIRED, "external_action_unresolved")
            elif self.task.lifecycle_state == TaskState.VERIFYING:
                self._transition(TaskState.SUCCEEDED, "execution_verified")
            return

        if outcome.status == ExecutionStatus.CANCELLED:
            if not self.task.cancellation_requested:
                previous = self.task
                candidate = previous.request_cancellation(
                    expected_version=previous.version,
                    reason_code="execution_cancelled",
                    now=max(self._clock(), previous.updated_at),
                )
                self._commit_candidate(candidate, expected_version=previous.version)
            if unresolved_actions:
                self._transition(TaskState.RECONCILIATION_REQUIRED, "cancelled_action_unresolved")
            elif outcome.execution_stopped:
                previous = self.task
                candidate = previous.complete_cancellation(
                    expected_version=previous.version,
                    execution_stopped=True,
                    reason_code="execution_stopped_after_cancel",
                    now=max(self._clock(), previous.updated_at),
                )
                self._commit_candidate(candidate, expected_version=previous.version)
            else:
                self._transition(TaskState.NEEDS_USER, "cancellation_stop_unconfirmed")
            return

        if unresolved_actions:
            self._transition(TaskState.RECONCILIATION_REQUIRED, "external_action_unresolved")
        elif outcome.status == ExecutionStatus.FAILED:
            self._transition(TaskState.FAILED, "execution_failed")
        elif outcome.status == ExecutionStatus.REJECTED:
            if self.task.lifecycle_state == TaskState.VALIDATING:
                self._transition(TaskState.REJECTED, "plan_rejected")
            else:
                self._transition(TaskState.NEEDS_USER, "execution_rejected_after_validation")
        else:
            self._transition(TaskState.NEEDS_USER, "execution_outcome_unknown")

    def _record_progress(self, outcome: ExecutionOutcome) -> None:
        if self.task.lifecycle_state in {TaskState.CREATED, TaskState.VALIDATING, TaskState.REJECTED}:
            return
        task_steps = {step.step_id for step in self.task.steps}
        completed = 0
        current = None
        for step in outcome.steps:
            step_id = step.step_id.removeprefix("step_")
            if step_id not in task_steps:
                continue
            if step.status == StepExecutionStatus.COMPLETED:
                completed += 1
            elif step.status == StepExecutionStatus.RUNNING:
                current = step_id
        progress = TaskProgress(
            completed_steps=min(completed, len(self.task.steps)),
            total_steps=len(self.task.steps),
            current_step_id=current,
        )
        previous = self.task
        candidate = previous.update_progress(
            progress,
            expected_version=previous.version,
            reason_code="execution_progress_recorded",
            now=max(self._clock(), previous.updated_at),
        )
        self._commit_candidate(candidate, expected_version=previous.version)

    def request_cancellation(self, reason_code: str = "user_cancellation_requested") -> TaskRecord:
        """Persist a cancellation request separately from stop acknowledgement."""
        previous = self.task
        candidate = previous.request_cancellation(
            expected_version=previous.version,
            reason_code=reason_code,
            now=max(self._clock(), previous.updated_at),
        )
        if candidate is previous:
            return self.task
        self._commit_candidate(candidate, expected_version=previous.version)
        return self.task

    def acknowledge_cancellation(self, *, execution_stopped: bool) -> TaskRecord:
        """Persist stop confirmation; a request alone never marks cancellation complete."""
        previous = self.task
        candidate = previous.complete_cancellation(
            expected_version=previous.version,
            execution_stopped=execution_stopped,
            now=max(self._clock(), previous.updated_at),
        )
        self._commit_candidate(candidate, expected_version=previous.version)
        return self.task

    def mark_outcome_unavailable(self) -> None:
        """Persist an explicit unknown outcome; never infer success from a summary."""
        if self.task.lifecycle_state in {
            TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED, TaskState.REJECTED,
            TaskState.NEEDS_USER, TaskState.RECONCILIATION_REQUIRED,
        }:
            return

        now = max(self._clock(), self.task.updated_at)
        outcome = ExecutionOutcome(
            status=ExecutionStatus.UNKNOWN,
            summary="Execution outcome unavailable",
            steps=(),
            verification_status=VerificationStatus.UNKNOWN,
            plan_validated=None,
            execution_started=self._execution_started_at is not None,
            execution_stopped=False,
            cancellation_requested=self.task.cancellation_requested,
            failure_code="outcome_unavailable",
            started_at=self._execution_started_at or now,
            finished_at=now,
            duration_seconds=0.0,
            execution_id=self.execution_id or str(uuid4()),
            task_id=self.task.task_id,
        )
        self._apply_and_commit_outcome(outcome)


class TaskTrackingStatus(str, Enum):
    TRACKED = "TRACKED"
    UNTRACKED = "UNTRACKED"
    IN_MEMORY_ONLY = "IN_MEMORY_ONLY"
    PERSISTENCE_UNCERTAIN = "PERSISTENCE_UNCERTAIN"


@dataclass(frozen=True)
class TaskExecutionReport:
    """Engine report separating durable tracking from executor outcome."""

    tracking_status: TaskTrackingStatus
    outcome: ExecutionOutcome | None
    task_id: str | None
    lifecycle_state: TaskState | None
    cloud_migration_eligible: bool = False
    unattended_retry_eligible: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.tracking_status, TaskTrackingStatus):
            object.__setattr__(self, "tracking_status", TaskTrackingStatus(self.tracking_status))
        if self.tracking_status == TaskTrackingStatus.UNTRACKED:
            if self.task_id is not None or self.lifecycle_state is not None:
                raise ValueError("untracked execution cannot claim a task record")
            if self.cloud_migration_eligible or self.unattended_retry_eligible:
                raise ValueError("untracked execution cannot be migrated or retried automatically")
        else:
            if self.task_id is None or not isinstance(self.lifecycle_state, TaskState):
                raise ValueError("tracked task reports require task ID and lifecycle state")
            if self.tracking_status != TaskTrackingStatus.TRACKED and (
                self.cloud_migration_eligible or self.unattended_retry_eligible
            ):
                raise ValueError("non-durable task reports cannot be migrated or retried automatically")

    @classmethod
    def from_adapter(
        cls,
        adapter: TaskLifecycleAdapter | None,
        outcome: ExecutionOutcome | None,
    ) -> "TaskExecutionReport":
        if adapter is None:
            return cls(
                tracking_status=TaskTrackingStatus.UNTRACKED,
                outcome=outcome,
                task_id=None,
                lifecycle_state=None,
            )
        status = adapter.tracking_status
        task = adapter.task
        durable = status == TaskTrackingStatus.TRACKED
        return cls(
            tracking_status=status,
            outcome=outcome,
            task_id=task.task_id,
            lifecycle_state=task.lifecycle_state,
            cloud_migration_eligible=task.cloud_migration_eligible if durable else False,
            unattended_retry_eligible=task.unattended_retry_eligible if durable else False,
        )

    @property
    def execution_status(self) -> str:
        return self.outcome.status.value if self.outcome is not None else "UNAVAILABLE"

    @property
    def successful_tracked_execution(self) -> bool:
        return (
            self.tracking_status == TaskTrackingStatus.TRACKED
            and self.outcome is not None
            and self.outcome.status == ExecutionStatus.SUCCEEDED
            and self.lifecycle_state == TaskState.SUCCEEDED
        )
