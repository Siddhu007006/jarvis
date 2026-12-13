"""
core/executor.py — Execution Orchestrator for Jarvis.

V5.1: Thin wrapper around ExecutionGraph.

This module exists for backward compatibility. The actual execution
logic lives in core/execution_graph.py which provides:
  - DAG-based execution (not linear step loops)
  - Fallback chains per node (different approaches to same goal)
  - Typed recovery per FailureType (focus_lost -> refocus, etc.)
  - Critical path cascading (failed app open -> skip downstream)
  - Partial success tracking (3/5 steps = 60%)
  - Stabilization windows (wait before verify)
  - Full execution logs (every attempt, every fallback)

Pipeline per node:
    snapshot_before() -> execute -> stabilize -> verify -> recover/retry/fallback

The executor also emits TASK_STARTED / TASK_COMPLETED events on the bus
for the state manager and UI to track progress.
"""

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from core.execution_outcome import (
    ExecutionOutcome,
    ExecutionPhase,
    ExecutionSignal,
    ExecutionStatus,
    StepExecutionOutcome,
    StepExecutionStatus,
    VerificationStatus,
)

log = logging.getLogger(__name__)


def execute_plan(plan: dict, tool_runner, screenshot_fn=None) -> str:
    """
    Execute a plan's steps using the Execution Graph Engine.

    Concept: This function is the bridge between the old API
    (planner outputs a plan dict) and the new execution model
    (plan dict -> ExecutionGraph -> run_graph).

    The function signature is UNCHANGED from V5.0 for backward
    compatibility. All callers (engine.py) continue to work.

    Args:
        plan: Dict with 'goal' and 'steps' from planner.create_plan()
        tool_runner: Callable(tool_name, params) -> str that runs a tool
        screenshot_fn: Optional callable() -> bytes for visual context

    Returns:
        Summary string of what was accomplished.
    """
    return _execute_plan(
        plan, tool_runner, screenshot_fn=screenshot_fn,
        cancel_event=None, on_signal=None, capture_errors=False,
    ).summary


def execute_plan_with_outcome(
    plan: dict,
    tool_runner,
    screenshot_fn=None,
    *,
    cancel_event: threading.Event | None = None,
    on_signal: Callable[[ExecutionSignal], None] | None = None,
    execution_id: str | None = None,
    task_id: str | None = None,
    tool_runner_with_context=None,
) -> ExecutionOutcome:
    """Execute a plan and return typed evidence while preserving legacy execution.

    The optional observer receives content-free phase signals. It may update a
    caller-owned task contract, but the executor never changes task lifecycle.
    Unexpected execution exceptions become UNKNOWN here; legacy
    :func:`execute_plan` retains its prior exception behavior.
    """
    return _execute_plan(
        plan, tool_runner, screenshot_fn=screenshot_fn,
        cancel_event=cancel_event, on_signal=on_signal, capture_errors=True,
        execution_id=execution_id, task_id=task_id,
        tool_runner_with_context=tool_runner_with_context,
    )


def _execute_plan(
    plan: dict,
    tool_runner,
    *,
    screenshot_fn=None,
    cancel_event: threading.Event | None,
    on_signal: Callable[[ExecutionSignal], None] | None,
    capture_errors: bool,
    execution_id: str | None = None,
    task_id: str | None = None,
    tool_runner_with_context=None,
) -> ExecutionOutcome:
    from core.planner import validate_plan
    from core.execution_graph import ExecutionGraph, NodeStatus, run_graph
    from core.validator import Validator

    started_at = datetime.now(timezone.utc)
    started_clock = time.perf_counter()
    execution_id = execution_id or str(uuid4())
    execution_started = False
    plan_validated: bool | None = None

    def emit(phase: ExecutionPhase, outcome: ExecutionOutcome | None = None) -> None:
        if on_signal is None:
            return
        try:
            on_signal(ExecutionSignal(
                phase=phase,
                outcome=outcome,
                execution_id=execution_id,
                task_id=task_id,
            ))
        except Exception as exc:
            log.warning("Task lifecycle observer failed (%s)", type(exc).__name__)

    def finish(
        status: ExecutionStatus,
        summary: str,
        *,
        steps: tuple[StepExecutionOutcome, ...] = (),
        verification: VerificationStatus = VerificationStatus.NOT_RUN,
        validated: bool | None,
        started: bool,
        stopped: bool = True,
        failure_code: str | None = None,
    ) -> ExecutionOutcome:
        ended_at = datetime.now(timezone.utc)
        outcome = ExecutionOutcome(
            status=status,
            summary=summary,
            steps=steps,
            verification_status=verification,
            plan_validated=validated,
            execution_started=started,
            execution_stopped=stopped,
            cancellation_requested=bool(cancel_event and cancel_event.is_set()),
            failure_code=failure_code,
            started_at=started_at,
            finished_at=ended_at,
            duration_seconds=max(0.0, time.perf_counter() - started_clock),
            execution_id=execution_id,
            task_id=task_id,
        )
        emit(ExecutionPhase.EXECUTION_FINISHED, outcome)
        return outcome

    emit(ExecutionPhase.VALIDATION_STARTED)
    try:
        is_valid, warnings = validate_plan(plan)
        plan_validated = bool(is_valid)
        if not is_valid:
            error_msg = f"Plan rejected: {'; '.join(warnings)}"
            log.error("Plan rejected: %s", error_msg)
            return finish(
                ExecutionStatus.REJECTED, error_msg,
                validated=False, started=False, failure_code="plan_rejected",
            )

        graph = ExecutionGraph.from_plan(plan)
        if not graph.nodes:
            return finish(
                ExecutionStatus.REJECTED, "No steps in plan.",
                validated=False, started=False, failure_code="empty_plan",
            )

        emit(ExecutionPhase.PLAN_VALIDATED)
        if cancel_event is not None and cancel_event.is_set():
            return finish(
                ExecutionStatus.CANCELLED, "Execution cancelled before it started.",
                validated=True, started=False, failure_code="cancelled_before_start",
            )

        validator = Validator()
        log.info("Executor: delegating %d nodes to graph runner for '%s'",
                 len(graph.nodes), graph.goal[:60])
        execution_started = True
        emit(ExecutionPhase.EXECUTION_STARTED)
        result = run_graph(
            graph=graph,
            tool_runner=tool_runner,
            validator=validator,
            screenshot_fn=screenshot_fn,
            max_replans=2,
            cancel_event=cancel_event,
            tool_runner_with_context=tool_runner_with_context,
        )

        steps = tuple(_step_outcome(node) for node in graph.nodes.values())
        statuses = [getattr(node, "status", NodeStatus.PENDING) for node in graph.nodes.values()]
        all_completed = bool(statuses) and all(status == NodeStatus.COMPLETED for status in statuses)
        all_verified = all(
            getattr(node, "validation", None) is not None
            and bool(getattr(getattr(node, "validation", None), "success", False))
            for node in graph.nodes.values()
        )
        has_incomplete = any(status in {NodeStatus.PENDING, NodeStatus.RUNNING} for status in statuses)
        cancelled = bool(cancel_event and cancel_event.is_set())

        if cancelled:
            status = ExecutionStatus.CANCELLED
            verification = VerificationStatus.UNKNOWN
            failure_code = "execution_cancelled"
        elif has_incomplete:
            status = ExecutionStatus.UNKNOWN
            verification = VerificationStatus.UNKNOWN
            failure_code = "graph_incomplete"
        elif all_completed and all_verified:
            status = ExecutionStatus.SUCCEEDED
            verification = VerificationStatus.PASSED
            failure_code = None
        elif all_completed:
            status = ExecutionStatus.UNKNOWN
            verification = VerificationStatus.UNKNOWN
            failure_code = "verification_unavailable"
        else:
            completed_count = sum(status == NodeStatus.COMPLETED for status in statuses)
            status = ExecutionStatus.PARTIAL if completed_count else ExecutionStatus.FAILED
            verification = VerificationStatus.FAILED
            failure_code = "step_execution_failed"

        for entry in graph.to_execution_log():
            status_icon = {"completed": "done", "failed": "FAIL", "skipped": "SKIP"}.get(entry["status"], "?")
            log.info("  [%s] %s: %s (%s, %d attempts)",
                     status_icon, entry["node_id"], entry["description"][:40],
                     entry["status"], entry["attempts"])
        return finish(
            status, result, steps=steps, verification=verification,
            validated=True, started=True, stopped=True, failure_code=failure_code,
        )
    except Exception as exc:
        if not capture_errors:
            raise
        log.error("Typed plan execution failed (%s)", type(exc).__name__)
        return finish(
            ExecutionStatus.UNKNOWN,
            "Execution outcome unavailable.",
            validated=plan_validated,
            started=execution_started,
            stopped=False,
            failure_code="executor_error",
        )


def _step_outcome(node) -> StepExecutionOutcome:
    from core.execution_graph import NodeStatus

    status_map = {
        NodeStatus.PENDING: StepExecutionStatus.PENDING,
        NodeStatus.RUNNING: StepExecutionStatus.RUNNING,
        NodeStatus.COMPLETED: StepExecutionStatus.COMPLETED,
        NodeStatus.FAILED: StepExecutionStatus.FAILED,
        NodeStatus.SKIPPED: StepExecutionStatus.SKIPPED,
    }
    validation = getattr(node, "validation", None)
    validation_passed = getattr(validation, "success", None) if validation is not None else None
    failure_type = getattr(validation, "failure_type", None) if validation is not None else None
    failure_code = getattr(failure_type, "value", None)
    started = getattr(node, "started_at", None)
    completed = getattr(node, "completed_at", None)
    duration = max(0.0, completed - started) if started is not None and completed is not None else None
    return StepExecutionOutcome(
        step_id=str(getattr(node, "id", "unknown_step")),
        operation=str(getattr(node, "tool", "unknown_operation")),
        status=status_map[getattr(node, "status", NodeStatus.PENDING)],
        attempts=int(getattr(node, "attempts", 0)),
        verification_passed=bool(validation_passed) if validation_passed is not None else None,
        failure_code=str(failure_code) if failure_code else None,
        duration_seconds=duration,
    )

