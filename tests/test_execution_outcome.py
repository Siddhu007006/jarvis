from __future__ import annotations

import threading
import unittest
import json
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from core.execution_outcome import (
    ExecutionOutcome,
    ExecutionPhase,
    ExecutionSignal,
    ExecutionStatus,
    StepExecutionOutcome,
    StepExecutionStatus,
    VerificationStatus,
)
from core.task_contract import (
    ExternalActionCondition,
    SideEffectStatus,
    TaskRecord,
    TaskState,
)
from core.task_lifecycle_adapter import (
    TaskExecutionReport,
    TaskLifecycleAdapter,
    TaskTrackingStatus,
)
from core.executor import execute_plan, execute_plan_with_outcome
from core.engine import JarvisEngine
from core.telemetry import TelemetryRecorder


class FakeValidation:
    def __init__(self, success: bool):
        self.success = success
        self.failure_type = None if success else type("Failure", (), {"value": "not_verified"})()


class FakeNode:
    def __init__(self, node_id: str, status: str = "completed", success: bool = True):
        from core.execution_graph import NodeStatus

        self.id = node_id
        self.tool = "open_app"
        self.status = NodeStatus(status)
        self.attempts = 1
        self.validation = FakeValidation(success) if status in {"completed", "failed"} else None
        self.started_at = 10.0
        self.completed_at = 10.1 if status in {"completed", "failed", "skipped"} else None


class FakeGraph:
    last = None

    def __init__(self, statuses):
        self.goal = "private goal"
        self.nodes = {
            f"step_{index}": FakeNode(f"step_{index}", status, status == "completed")
            for index, status in enumerate(statuses, 1)
        }
        FakeGraph.last = self

    @classmethod
    def from_plan(cls, _plan):
        return cls(("completed",))

    def to_execution_log(self):
        return []


class ExecutionOutcomeTests(unittest.TestCase):
    def run_fake(self, statuses=("completed",), *, valid=True, cancel_event=None,
                 run_error=None, on_signal=None, execution_id=None, task_id=None):
        class Graph(FakeGraph):
            @classmethod
            def from_plan(cls, _plan):
                return cls(statuses)

        def run_graph(**_kwargs):
            if run_error:
                raise run_error
            return "Human-readable summary"

        with patch("core.planner.validate_plan", return_value=(valid, ["invalid"] if not valid else [])), \
                patch("core.execution_graph.ExecutionGraph", Graph), \
                patch("core.execution_graph.run_graph", side_effect=run_graph), \
                patch("core.validator.Validator", return_value=object()):
            return execute_plan_with_outcome(
                {"goal": "sensitive", "steps": [{"tool": "open_app"}]},
                lambda *_: "sensitive result",
                cancel_event=cancel_event,
                on_signal=on_signal,
                execution_id=execution_id,
                task_id=task_id,
            )

    def test_all_steps_must_be_completed_and_verified_for_success(self):
        result = self.run_fake()
        self.assertEqual(result.status, ExecutionStatus.SUCCEEDED)
        self.assertEqual(result.verification_status, VerificationStatus.PASSED)
        self.assertTrue(result.execution_started)
        self.assertTrue(result.execution_stopped)
        self.assertTrue(result.steps[0].verification_passed)
        self.assertFalse(hasattr(result.steps[0], "result"))

    def test_execution_and_phase_signals_share_execution_and_task_ids(self):
        signals = []
        result = self.run_fake(
            on_signal=signals.append,
            execution_id="execution-123",
            task_id="task-456",
        )
        self.assertEqual(result.execution_id, "execution-123")
        self.assertEqual(result.task_id, "task-456")
        self.assertTrue(signals)
        self.assertTrue(all(signal.execution_id == "execution-123" for signal in signals))
        self.assertTrue(all(signal.task_id == "task-456" for signal in signals))

    def test_partial_and_failed_status_come_from_graph_states(self):
        partial = self.run_fake(("completed", "failed", "skipped"))
        failed = self.run_fake(("failed", "skipped"))
        self.assertEqual(partial.status, ExecutionStatus.PARTIAL)
        self.assertEqual(failed.status, ExecutionStatus.FAILED)
        self.assertEqual(partial.steps[0].status.value, "COMPLETED")
        self.assertEqual(partial.steps[1].status.value, "FAILED")

    def test_incomplete_graph_is_unknown_not_success(self):
        result = self.run_fake(("completed", "pending"))
        self.assertEqual(result.status, ExecutionStatus.UNKNOWN)
        self.assertEqual(result.verification_status, VerificationStatus.UNKNOWN)

    def test_invalid_plan_is_rejected_without_starting_execution(self):
        result = self.run_fake(valid=False)
        self.assertEqual(result.status, ExecutionStatus.REJECTED)
        self.assertFalse(result.execution_started)
        self.assertEqual(result.verification_status, VerificationStatus.NOT_RUN)

    def test_cancel_before_execution_is_reported_as_cancelled(self):
        cancel = threading.Event()
        cancel.set()
        result = self.run_fake(cancel_event=cancel)
        self.assertEqual(result.status, ExecutionStatus.CANCELLED)
        self.assertTrue(result.cancellation_requested)
        self.assertFalse(result.execution_started)
        self.assertTrue(result.execution_stopped)

    def test_lifecycle_adapter_maps_failure_unknown_rejection_and_cancellation(self):
        task_spec = {"steps": [{"step": 1, "tool": "open_app"}]}

        def adapter_for_task():
            return TaskLifecycleAdapter(TaskRecord.from_legacy_plan(task_spec))

        failed_adapter = adapter_for_task()
        failed = self.run_fake(("failed",), on_signal=failed_adapter.on_execution_signal)
        self.assertEqual(failed.status, ExecutionStatus.FAILED)
        self.assertEqual(failed_adapter.task.lifecycle_state, TaskState.FAILED)

        unknown_adapter = adapter_for_task()
        unknown = self.run_fake(("pending",), on_signal=unknown_adapter.on_execution_signal)
        self.assertEqual(unknown.status, ExecutionStatus.UNKNOWN)
        self.assertEqual(unknown_adapter.task.lifecycle_state, TaskState.NEEDS_USER)

        rejected_adapter = adapter_for_task()
        rejected = self.run_fake(valid=False, on_signal=rejected_adapter.on_execution_signal)
        self.assertEqual(rejected.status, ExecutionStatus.REJECTED)
        self.assertEqual(rejected_adapter.task.lifecycle_state, TaskState.REJECTED)

        cancelled_adapter = adapter_for_task()
        cancel_event = threading.Event()
        cancel_event.set()
        cancelled = self.run_fake(cancel_event=cancel_event, on_signal=cancelled_adapter.on_execution_signal)
        self.assertEqual(cancelled.status, ExecutionStatus.CANCELLED)
        self.assertEqual(cancelled_adapter.task.lifecycle_state, TaskState.CANCELLED)

    def test_typed_path_converts_executor_exception_to_unknown(self):
        result = self.run_fake(run_error=RuntimeError("private error text"))
        self.assertEqual(result.status, ExecutionStatus.UNKNOWN)
        self.assertEqual(result.failure_code, "executor_error")
        self.assertNotIn("private error text", result.summary)

    def test_untracked_report_cannot_claim_success_migration_or_retry(self):
        outcome = self.run_fake()
        report = TaskExecutionReport.from_adapter(None, outcome)
        self.assertEqual(report.tracking_status, TaskTrackingStatus.UNTRACKED)
        self.assertFalse(report.successful_tracked_execution)
        self.assertFalse(report.cloud_migration_eligible)
        self.assertFalse(report.unattended_retry_eligible)
        with self.assertRaises(ValueError):
            TaskExecutionReport(
                TaskTrackingStatus.UNTRACKED,
                outcome,
                None,
                None,
                cloud_migration_eligible=True,
            )

    def test_missing_typed_outcome_keeps_task_in_needs_user(self):
        adapter = TaskLifecycleAdapter(TaskRecord.from_legacy_plan({
            "steps": [{"tool": "open_app"}],
        }))
        adapter.mark_outcome_unavailable()
        report = TaskExecutionReport.from_adapter(adapter, None)
        self.assertEqual(report.tracking_status, TaskTrackingStatus.IN_MEMORY_ONLY)
        self.assertEqual(report.execution_status, "UNAVAILABLE")
        self.assertEqual(report.lifecycle_state, TaskState.NEEDS_USER)
        self.assertFalse(report.successful_tracked_execution)
        self.assertFalse(report.cloud_migration_eligible)
        self.assertFalse(report.unattended_retry_eligible)

    def test_legacy_api_keeps_its_exception_behavior(self):
        with patch("core.planner.validate_plan", return_value=(True, [])), \
                patch("core.execution_graph.ExecutionGraph", FakeGraph), \
                patch("core.execution_graph.run_graph", side_effect=RuntimeError("legacy error")), \
                patch("core.validator.Validator", return_value=object()):
            with self.assertRaisesRegex(RuntimeError, "legacy error"):
                execute_plan({"goal": "goal", "steps": [{"tool": "open_app"}]}, lambda *_: "ok")

    def test_engine_owned_adapter_maps_outcome_and_requires_action_reconciliation(self):
        now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        task = TaskRecord.create(steps=TaskRecord.from_legacy_plan(
            {"steps": [{"tool": "open_app"}]}, now=now,
        ).steps, now=now)
        adapter = TaskLifecycleAdapter(task, clock=lambda: now)
        event_outcomes = []
        with patch("core.planner.validate_plan", return_value=(True, [])), \
                patch("core.execution_graph.ExecutionGraph", FakeGraph), \
                patch("core.execution_graph.run_graph", return_value="ok"), \
                patch("core.validator.Validator", return_value=object()):
            outcome = execute_plan_with_outcome(
                {"goal": "not retained", "steps": [{"tool": "open_app"}]},
                lambda *_: "tool result",
                on_signal=lambda signal: (adapter.on_execution_signal(signal), event_outcomes.append(signal.phase)),
            )
        self.assertEqual(outcome.status, ExecutionStatus.SUCCEEDED)
        self.assertEqual(adapter.task.lifecycle_state, TaskState.SUCCEEDED)
        self.assertEqual(adapter.task.progress.completed_steps, 1)
        self.assertEqual(event_outcomes[-1].value, "EXECUTION_FINISHED")

        task = TaskRecord.create(now=now).record_side_effect(
            ExternalActionCondition("send-mail", SideEffectStatus.IN_FLIGHT),
            expected_version=0,
            now=now,
        )
        adapter = TaskLifecycleAdapter(task, clock=lambda: now)
        for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                      ExecutionPhase.EXECUTION_STARTED):
            adapter.on_execution_signal(ExecutionSignal(phase))
        adapter.on_execution_signal(ExecutionSignal(
            ExecutionPhase.EXECUTION_FINISHED,
            outcome,
        ))
        self.assertEqual(adapter.task.lifecycle_state, TaskState.RECONCILIATION_REQUIRED)

    def test_engine_agent_task_uses_typed_outcome_and_preserves_summary(self):
        now = datetime.now(timezone.utc)
        summary = "Completed all 1 steps for: local task"
        outcome = ExecutionOutcome(
            status=ExecutionStatus.SUCCEEDED,
            summary=summary,
            steps=(StepExecutionOutcome(
                "step_1", "open_app", StepExecutionStatus.COMPLETED, 1, True,
                duration_seconds=0.01,
            ),),
            verification_status=VerificationStatus.PASSED,
            plan_validated=True,
            execution_started=True,
            execution_stopped=True,
            cancellation_requested=False,
            failure_code=None,
            started_at=now,
            finished_at=now,
            duration_seconds=0.01,
        )

        class UI:
            def set_state(self, *_args):
                pass

        class Validation:
            success = True
            confidence = 1.0
            failure_type = type("Failure", (), {"value": "none"})()
            detail = "verified"
            verification_method = "test"

            def to_result_string(self):
                return ""

            def to_dict(self):
                return {
                    "success": self.success,
                    "confidence": self.confidence,
                    "failure_type": self.failure_type.value,
                    "verification_method": self.verification_method,
                }

        class ValidatorStub:
            def snapshot_before(self, _tool):
                return {}

            def verify(self, *_args):
                return Validation()

        engine = JarvisEngine.__new__(JarvisEngine)
        engine.ui = UI()
        plan = {"goal": "private goal", "steps": [{"step": 1, "tool": "open_app", "parameters": {}}]}

        def execute_with_signals(_plan, _runner, *, on_signal, **kwargs):
            bound_outcome = replace(
                outcome,
                execution_id=kwargs["execution_id"],
                task_id=kwargs["task_id"],
            )
            on_signal(ExecutionSignal(ExecutionPhase.VALIDATION_STARTED))
            on_signal(ExecutionSignal(ExecutionPhase.PLAN_VALIDATED))
            on_signal(ExecutionSignal(ExecutionPhase.EXECUTION_STARTED))
            on_signal(ExecutionSignal(ExecutionPhase.EXECUTION_FINISHED, bound_outcome))
            return bound_outcome

        with tempfile.TemporaryDirectory() as directory:
            from core.task_store import SQLiteTaskStore
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch("core.world_state.get_world_state", return_value=None), \
                    patch("core.validator.Validator", return_value=ValidatorStub()), \
                    patch("core.app_profiles.match_workflow", return_value=plan), \
                    patch("core.engine.get_cached_workflow", return_value=None), \
                    patch("core.engine.execute_plan_with_outcome", side_effect=execute_with_signals) as execute, \
                    patch("core.engine.save_workflow") as save_workflow, \
                    patch("core.engine._get_flogger", return_value=None):
                result = engine._execute_tool_local("agent_task", {"goal": "private goal"})

        self.assertEqual(result, summary)
        execute.assert_called_once()
        self.assertTrue(callable(execute.call_args.kwargs["on_signal"]))
        save_workflow.assert_called_once_with("private goal", plan)

        save_workflow.reset_mock()
        partial_outcome = replace(
            outcome,
            status=ExecutionStatus.PARTIAL,
            verification_status=VerificationStatus.FAILED,
        )
        outcome = partial_outcome
        with tempfile.TemporaryDirectory() as directory:
            from core.task_store import SQLiteTaskStore
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch("core.world_state.get_world_state", return_value=None), \
                    patch("core.validator.Validator", return_value=ValidatorStub()), \
                    patch("core.app_profiles.match_workflow", return_value=plan), \
                    patch("core.engine.get_cached_workflow", return_value=None), \
                    patch("core.engine.execute_plan_with_outcome", side_effect=execute_with_signals), \
                    patch("core.engine.save_workflow", save_workflow), \
                    patch("core.engine._get_flogger", return_value=None):
                # The human summary still says completed; lifecycle/cache decisions
                # must follow typed execution evidence.
                engine._execute_tool_local("agent_task", {"goal": "private goal"})
        save_workflow.assert_not_called()

    def test_engine_agent_task_integrates_real_graph_with_safe_fake_tool(self):
        from core.task_lifecycle_adapter import TaskLifecycleAdapter as Adapter

        class UI:
            def set_state(self, *_args):
                pass

        class Validation:
            success = True
            confidence = 1.0
            failure_type = type("Failure", (), {"value": "none"})()
            detail = "controlled test verification"
            verification_method = "test-double"

            def to_result_string(self):
                return ""

            def to_dict(self):
                return {
                    "success": self.success,
                    "confidence": self.confidence,
                    "failure_type": self.failure_type.value,
                    "verification_method": self.verification_method,
                }

        class ValidatorStub:
            def snapshot_before(self, _tool):
                return {}

            def verify(self, *_args):
                return Validation()

        plan = {
            "goal": "safe typed-outcome integration",
            "steps": [{
                "step": 1,
                "tool": "system_control",
                "description": "controlled fake battery read",
                "parameters": {"action": "battery"},
            }],
        }
        engine = JarvisEngine.__new__(JarvisEngine)
        engine.ui = UI()
        adapters = []

        def create_adapter(task, **kwargs):
            adapter = Adapter(task, **kwargs)
            if "store" in kwargs:
                adapters.append(adapter)
            return adapter

        with tempfile.TemporaryDirectory() as directory:
            from core.task_store import SQLiteTaskStore
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            output_path = Path(directory) / "task-telemetry.jsonl"
            recorder = TelemetryRecorder(output_path, run_id="controlled-integration")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch("core.world_state.get_world_state", return_value=None), \
                    patch("core.validator.Validator", ValidatorStub), \
                    patch("core.app_profiles.match_workflow", return_value=plan), \
                    patch("core.engine.get_cached_workflow", return_value=None), \
                    patch("core.engine.system_control", return_value="safe fake result"), \
                    patch("core.engine.save_workflow") as save_workflow, \
                    patch("core.engine._get_flogger", return_value=None), \
                    patch("core.events.get_bus", return_value=None), \
                    patch("core.telemetry.get_runtime_telemetry_recorder", return_value=recorder), \
                    patch("core.engine.execute_plan_with_outcome", wraps=execute_plan_with_outcome) as execute, \
                    patch("core.task_lifecycle_adapter.TaskLifecycleAdapter", side_effect=create_adapter):
                result = engine._execute_tool_local("agent_task", {"goal": plan["goal"]})
            telemetry_rows = [
                json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()
            ]

        self.assertIn("Completed all 1 steps", result)
        self.assertEqual(len(adapters), 1)
        self.assertEqual(adapters[0].task.lifecycle_state, TaskState.SUCCEEDED)
        execute.assert_called_once()
        self.assertEqual(execute.call_args.kwargs["task_id"], adapters[0].task.task_id)
        self.assertTrue(execute.call_args.kwargs["execution_id"])
        self.assertEqual(
            {row["execution_id"] for row in telemetry_rows},
            {execute.call_args.kwargs["execution_id"]},
        )
        self.assertEqual({row.get("task_id") for row in telemetry_rows}, {adapters[0].task.task_id})
        self.assertEqual([row["record_type"] for row in telemetry_rows], [
            "execution", "execution_step", "execution",
        ])
        save_workflow.assert_called_once_with(plan["goal"], plan)

    def test_engine_does_not_start_unsafe_task_without_durable_metadata(self):
        now = datetime.now(timezone.utc)
        outcome = ExecutionOutcome(
            status=ExecutionStatus.SUCCEEDED,
            summary="Completed all 1 steps for: safe task",
            steps=(StepExecutionOutcome(
                "step_1", "web_search", StepExecutionStatus.COMPLETED, 1, True,
            ),),
            verification_status=VerificationStatus.PASSED,
            plan_validated=True,
            execution_started=True,
            execution_stopped=True,
            cancellation_requested=False,
            failure_code=None,
            started_at=now,
            finished_at=now,
            duration_seconds=0.01,
        )

        class UI:
            def set_state(self, *_args):
                pass

        plan = {"goal": "safe task", "steps": [{
            "step": 1, "tool": "web_search", "parameters": {"query": "safe test"},
        }]}
        engine = JarvisEngine.__new__(JarvisEngine)
        engine.ui = UI()
        with patch("core.world_state.get_world_state", return_value=None), \
                patch("core.validator.Validator", return_value=object()), \
                patch("core.app_profiles.match_workflow", return_value=plan), \
                patch("core.engine.get_cached_workflow", return_value=None), \
                patch("core.task_contract.TaskRecord.from_legacy_plan", side_effect=ValueError("bad metadata")), \
                patch("core.engine.execute_plan_with_outcome") as execute, \
                patch("core.engine.save_workflow") as save_workflow, \
                patch("core.engine._get_flogger", return_value=None), \
                self.assertLogs("core.engine", level="WARNING") as captured:
            result = engine._execute_tool_local("agent_task", {"goal": "safe task"})

        self.assertIn("not started", result)
        self.assertIn("operation not started", "\n".join(captured.output))
        execute.assert_not_called()
        save_workflow.assert_not_called()

    def test_engine_storage_creation_failure_does_not_start_planned_operation(self):
        from core.task_store import TaskStoreError

        class UI:
            def set_state(self, *_args):
                pass

        plan = {"goal": "do not run without persistence", "steps": [{
            "step": 1, "tool": "open_app", "parameters": {"app_name": "not executed"},
        }]}
        engine = JarvisEngine.__new__(JarvisEngine)
        engine.ui = UI()
        with patch("core.world_state.get_world_state", return_value=None), \
                patch("core.app_profiles.match_workflow", return_value=plan), \
                patch("core.engine.get_cached_workflow", return_value=None), \
                patch("core.task_store.get_default_task_store", side_effect=TaskStoreError("disk full")), \
                patch("core.engine.execute_plan_with_outcome") as execute, \
                patch("core.engine._get_flogger", return_value=None):
            result = engine._execute_tool_local("agent_task", {"goal": plan["goal"]})

        self.assertIn("not started", result)
        execute.assert_not_called()

    def test_engine_never_reports_success_when_final_persistence_fails(self):
        from core.task_store import SQLiteTaskStore, TaskStoreError

        class UI:
            def set_state(self, *_args):
                pass

        plan = {"goal": "durable final state", "steps": [{
            "step": 1, "tool": "web_search", "parameters": {"query": "private"},
        }]}
        now = datetime.now(timezone.utc)
        outcome = ExecutionOutcome(
            status=ExecutionStatus.SUCCEEDED,
            summary="unverified summary must not be presented as success",
            steps=(StepExecutionOutcome("step_1", "web_search", StepExecutionStatus.COMPLETED, 1, True),),
            verification_status=VerificationStatus.PASSED,
            plan_validated=True,
            execution_started=True,
            execution_stopped=True,
            cancellation_requested=False,
            failure_code=None,
            started_at=now,
            finished_at=now,
            duration_seconds=0.01,
        )
        engine = JarvisEngine.__new__(JarvisEngine)
        engine.ui = UI()

        def emit_success(_plan, _runner, *, on_signal, **kwargs):
            final = replace(outcome, execution_id=kwargs["execution_id"], task_id=kwargs["task_id"])
            for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                          ExecutionPhase.EXECUTION_STARTED):
                on_signal(ExecutionSignal(phase))
            try:
                on_signal(ExecutionSignal(ExecutionPhase.EXECUTION_FINISHED, final))
            except Exception:
                # The real typed executor isolates observer exceptions.
                pass
            return final

        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch.object(store, "finish_execution", side_effect=TaskStoreError("controlled storage failure")), \
                    patch("core.world_state.get_world_state", return_value=None), \
                    patch("core.app_profiles.match_workflow", return_value=plan), \
                    patch("core.engine.get_cached_workflow", return_value=None), \
                    patch("core.engine.execute_plan_with_outcome", side_effect=emit_success), \
                    patch("core.engine.save_workflow") as save_workflow, \
                    patch("core.engine._get_flogger", return_value=None):
                result = engine._execute_tool_local("agent_task", {"goal": plan["goal"]})

        self.assertIn("persistence failed", result)
        self.assertNotIn(outcome.summary, result)
        save_workflow.assert_not_called()

    def test_engine_missing_typed_outcome_requires_review_without_retrying(self):
        class UI:
            def set_state(self, *_args):
                pass

        plan = {"goal": "safe task", "steps": [{
            "step": 1, "tool": "open_app", "parameters": {"app_name": "not executed"},
        }]}
        engine = JarvisEngine.__new__(JarvisEngine)
        engine.ui = UI()
        adapters = []

        def create_adapter(task, **kwargs):
            adapter = TaskLifecycleAdapter(task, **kwargs)
            adapters.append(adapter)
            return adapter

        with tempfile.TemporaryDirectory() as directory:
            from core.task_store import SQLiteTaskStore
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch("core.world_state.get_world_state", return_value=None), \
                patch("core.validator.Validator", return_value=object()), \
                patch("core.app_profiles.match_workflow", return_value=plan), \
                patch("core.engine.get_cached_workflow", return_value=None), \
                patch("core.engine.execute_plan_with_outcome", side_effect=RuntimeError("executor unavailable")) as execute, \
                patch("core.executor.execute_plan") as legacy_execute, \
                patch("core.engine.save_workflow") as save_workflow, \
                patch("core.engine._get_flogger", return_value=None), \
                patch("core.task_lifecycle_adapter.TaskLifecycleAdapter", side_effect=create_adapter), \
                self.assertLogs("core.engine", level="INFO") as captured:
                result = engine._execute_tool_local("agent_task", {"goal": "safe task"})

        self.assertIn("outcome unavailable", result)
        execute.assert_called_once()
        legacy_execute.assert_not_called()
        save_workflow.assert_not_called()
        self.assertEqual(adapters[0].task.lifecycle_state, TaskState.NEEDS_USER)
        report_log = "\n".join(captured.output)
        self.assertIn("tracking=TRACKED execution=UNAVAILABLE", report_log)
        self.assertIn("lifecycle=NEEDS_USER", report_log)


if __name__ == "__main__":
    unittest.main()
