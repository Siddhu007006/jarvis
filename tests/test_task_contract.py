from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from inspect import signature
from unittest.mock import patch
from uuid import UUID

from core.task_contract import (
    ActionClassification,
    ArtifactRef,
    ExecutionLocation,
    ExternalActionCondition,
    ResourceRequirement,
    SideEffectStatus,
    TaskContractError,
    TaskProgress,
    TaskRecord,
    TaskState,
    TaskStep,
    TaskVersionConflict,
    VerificationRequirement,
)
from core.executor import execute_plan


class TaskContractTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    def test_creation_generates_stable_opaque_identity_and_attempt(self):
        task = TaskRecord.create(now=self.now)
        self.assertNotEqual(task.task_id, task.attempt_id)
        self.assertEqual(task.version, 0)
        self.assertEqual(task.lifecycle_state, TaskState.CREATED)
        self.assertEqual(task.task_id, str(UUID(task.task_id)))

    def test_transition_checks_expected_version_increments_and_records_reason_time(self):
        task = TaskRecord.create(now=self.now)
        validated = task.transition_to(
            TaskState.VALIDATING, expected_version=0, reason_code="input_checked",
            now=self.now + timedelta(seconds=1),
        )
        self.assertEqual(validated.version, 1)
        self.assertEqual(validated.transitions[-1].reason_code, "input_checked")
        self.assertEqual(validated.transitions[-1].occurred_at, self.now + timedelta(seconds=1))
        with self.assertRaises(TaskVersionConflict):
            validated.transition_to(TaskState.READY, expected_version=0, reason_code="validated")

    def test_invalid_transition_is_rejected(self):
        task = TaskRecord.create(now=self.now)
        with self.assertRaises(TaskContractError):
            task.transition_to(TaskState.SUCCEEDED, expected_version=0, reason_code="done")

    def test_step_dependency_cycles_are_rejected(self):
        with self.assertRaises(TaskContractError):
            TaskRecord.create(steps=(
                TaskStep("step-a", "open_app", ("step-b",)),
                TaskStep("step-b", "click", ("step-a",)),
            ), now=self.now)

    def test_parent_child_relationship_and_duplicates(self):
        parent = TaskRecord.create(now=self.now)
        child = TaskRecord.create(parent_task_id=parent.task_id, now=self.now)
        linked = parent.add_child(child.task_id, expected_version=0, now=self.now + timedelta(seconds=1))
        self.assertEqual(child.parent_task_id, linked.task_id)
        self.assertEqual(linked.child_task_ids, (child.task_id,))
        with self.assertRaises(TaskContractError):
            linked.add_child(child.task_id, expected_version=1, now=self.now + timedelta(seconds=2))

    def test_location_owner_and_fencing_fields_are_independent_of_lifecycle(self):
        task = TaskRecord.create(
            execution_location=ExecutionLocation.CLOUD,
            owner_id="worker-17", fencing_token=8, now=self.now,
        )
        self.assertEqual(task.lifecycle_state, TaskState.CREATED)
        self.assertEqual(task.execution_location, ExecutionLocation.CLOUD)
        self.assertEqual(task.owner_id, "worker-17")
        self.assertEqual(task.fencing_token, 8)

    def test_cancellation_request_is_not_terminal_until_stopped(self):
        task = TaskRecord.create(now=self.now)
        task = task.transition_to(TaskState.VALIDATING, expected_version=0, reason_code="begin", now=self.now)
        task = task.transition_to(TaskState.READY, expected_version=1, reason_code="valid", now=self.now)
        task = task.request_cancellation(expected_version=2, reason_code="user_cancel", now=self.now)
        self.assertTrue(task.cancellation_requested)
        self.assertEqual(task.lifecycle_state, TaskState.READY)
        with self.assertRaises(TaskContractError):
            task.transition_to(TaskState.RUNNING, expected_version=3, reason_code="start", now=self.now)
        with self.assertRaises(TaskContractError):
            task.complete_cancellation(expected_version=3, execution_stopped=False, now=self.now)
        cancelled = task.complete_cancellation(expected_version=3, execution_stopped=True, now=self.now)
        self.assertEqual(cancelled.lifecycle_state, TaskState.CANCELLED)
        self.assertEqual(cancelled.version, 4)

    def test_required_unresolved_side_effect_blocks_success_and_is_reconcilable(self):
        action = ExternalActionCondition(
            "send-message", SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION,
            idempotency_key="task-action-1",
        )
        task = TaskRecord.create(now=self.now)
        task = task.record_side_effect(action, expected_version=0, now=self.now)
        self.assertTrue(task.has_unresolved_required_side_effects)
        task = task.transition_to(TaskState.VALIDATING, expected_version=1, reason_code="valid", now=self.now)
        task = task.transition_to(TaskState.READY, expected_version=2, reason_code="ready", now=self.now)
        task = task.transition_to(TaskState.RUNNING, expected_version=3, reason_code="start", now=self.now)
        task = task.transition_to(TaskState.RECONCILIATION_REQUIRED, expected_version=4, reason_code="action_unknown", now=self.now)
        with self.assertRaises(TaskContractError):
            task.transition_to(TaskState.FAILED, expected_version=5, reason_code="failed", now=self.now)
        with self.assertRaises(TaskContractError):
            task.transition_to(TaskState.RUNNING, expected_version=5, reason_code="resume", now=self.now)
        task = task.record_side_effect(
            ExternalActionCondition("send-message", SideEffectStatus.RECONCILED,
                                    idempotency_key="task-action-1"),
            expected_version=5, now=self.now,
        )
        self.assertFalse(task.has_unresolved_required_side_effects)

    def test_success_requires_verification_and_resolved_required_actions(self):
        task = TaskRecord.create(now=self.now)
        for index, state in enumerate((TaskState.VALIDATING, TaskState.READY, TaskState.RUNNING, TaskState.VERIFYING)):
            task = task.transition_to(state, expected_version=index, reason_code="advance", now=self.now)
        task = task.transition_to(TaskState.SUCCEEDED, expected_version=4, reason_code="verified", now=self.now)
        self.assertEqual(task.lifecycle_state, TaskState.SUCCEEDED)

    def test_metadata_round_trip_and_no_legacy_content_copy(self):
        sensitive = "PRIVATE PROMPT SHOULD NOT BE COPIED"
        plan = {
            "goal": sensitive,
            "steps": [{
                "step": 1, "tool": "file_manager", "description": sensitive,
                "parameters": {"content": sensitive},
            }],
        }
        task = TaskRecord.from_legacy_plan(
            plan,
            input_artifacts=(ArtifactRef("artifact-1", "input"),),
            resource_requirements=(ResourceRequirement("vision", characterized=False),),
            privacy_policy_ref="policy-local-only",
            authorization_ref="grant-1",
            verification_requirements=(VerificationRequirement("result-check"),),
            now=self.now,
        )
        task = task.with_checkpoint(ArtifactRef("checkpoint-1", "checkpoint"), expected_version=0, now=self.now)
        payload = task.to_dict()
        encoded = json.dumps(payload)
        self.assertNotIn(sensitive, encoded)
        restored = TaskRecord.from_dict(payload)
        self.assertEqual(restored, task)
        self.assertEqual(restored.steps[0], TaskStep("1", "file_manager"))
        self.assertEqual(restored.steps[0].dependency_step_ids, ())

    def test_legacy_plan_step_order_becomes_typed_dependency_metadata(self):
        task = TaskRecord.from_legacy_plan({"steps": [
            {"tool": "open_app", "parameters": {"app_name": "secret app"}},
            {"tool": "click", "description": "private screen text", "parameters": {"target": "secret"}},
        ]}, now=self.now)
        self.assertEqual(task.steps[1].dependency_step_ids, ("1",))
        self.assertNotIn("secret", str(task.to_dict()))

    def test_legacy_operations_are_unknown_and_not_portable_or_retryable(self):
        task = TaskRecord.from_legacy_plan({"steps": [{
            "step": 1,
            "tool": "file_manager",
            "parameters": {"action": "read", "path": "private"},
            # Planner output must not authorize its own trust classification.
            "action_classification": "READ_ONLY",
            "cloud_portable": True,
            "idempotent": True,
            "unattended_retry_allowed": True,
        }]}, authorization_ref="auth-grant", privacy_policy_ref="privacy-policy", now=self.now)

        self.assertEqual(task.steps[0].action_classification, ActionClassification.UNKNOWN)
        self.assertFalse(task.cloud_migration_eligible)
        self.assertFalse(task.unattended_retry_eligible)
        payload = task.to_dict()
        for field in (
            "action_classification", "idempotent", "cloud_portable", "unattended_retry_allowed",
        ):
            payload["steps"][0].pop(field)
        restored = TaskRecord.from_dict(payload)
        self.assertEqual(restored.steps[0].action_classification, ActionClassification.UNKNOWN)
        self.assertFalse(restored.cloud_migration_eligible)
        self.assertFalse(restored.unattended_retry_eligible)

    def test_only_explicit_read_only_policy_can_enable_migration_or_retry(self):
        step = TaskStep(
            "1", "catalog_read",
            action_classification=ActionClassification.READ_ONLY,
            idempotent=True,
            cloud_portable=True,
            unattended_retry_allowed=True,
        )
        task = TaskRecord.create(
            steps=(step,),
            authorization_ref="auth-grant",
            privacy_policy_ref="privacy-policy",
            now=self.now,
        )
        self.assertTrue(task.cloud_migration_eligible)
        self.assertTrue(task.unattended_retry_eligible)

    def test_unknown_or_mutating_operations_cannot_self_enable_eligibility(self):
        with self.assertRaises(TaskContractError):
            TaskStep("1", "unknown_action", cloud_portable=True)
        with self.assertRaises(TaskContractError):
            TaskStep(
                "1", "delete_file",
                action_classification=ActionClassification.LOCAL_MUTATION,
                idempotent=True,
                unattended_retry_allowed=True,
            )

    def test_legacy_executor_call_signature_and_summary_return_remain_compatible(self):
        self.assertEqual(tuple(signature(execute_plan).parameters), ("plan", "tool_runner", "screenshot_fn"))

        class FakeGraph:
            nodes = {"1": object()}
            goal = "safe-goal"

            @classmethod
            def from_plan(cls, _plan):
                return cls()

            def to_execution_log(self):
                return []

        with patch("core.planner.validate_plan", return_value=(True, [])), \
                patch("core.execution_graph.ExecutionGraph", FakeGraph), \
                patch("core.execution_graph.run_graph", return_value="legacy summary"), \
                patch("core.validator.Validator", return_value=object()):
            result = execute_plan({"goal": "safe-goal", "steps": [{"tool": "noop"}]}, lambda *_: "ok")
        self.assertEqual(result, "legacy summary")

    def test_progress_must_match_declared_step_count_and_versions(self):
        task = TaskRecord.create(steps=(TaskStep("1", "open_app"),), now=self.now)
        with self.assertRaises(TaskContractError):
            task.update_progress(TaskProgress(0, 2), expected_version=0, now=self.now)
        updated = task.update_progress(TaskProgress(1, 1), expected_version=0, now=self.now)
        self.assertEqual(updated.version, 1)
        self.assertEqual(updated.progress.completed_steps, 1)


if __name__ == "__main__":
    unittest.main()
