from __future__ import annotations

import importlib
import sys
import tempfile
import types
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from core.action_gateway import (
    ActionApproval,
    ActionExecutionContext,
    ActionExecutionUncertain,
    ActionInvocationResult,
    ActionNeedsReconciliation,
    ActionRejected,
    DesktopCommandAuthorization,
    IdempotencyConflict,
    LOCAL_DEVICE_OWNER,
    LocalActionExecutionGateway,
    ReconciliationOutcome,
    TrustedActionRegistry,
)
from core.execution_outcome import ExecutionPhase, ExecutionSignal
from core.task_contract import (
    ActionClassification,
    ExecutionLocation,
    SideEffectStatus,
    TaskRecord,
    TaskState,
    TaskStep,
)
from core.task_lifecycle_adapter import TaskLifecycleAdapter
from core.task_store import SQLiteTaskStore, TaskStoreError


NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)


class FixedApprovalProvider:
    def __init__(self, approval=None):
        self.approval = approval
        self.requests = []

    def get_approval(self, request):
        self.requests.append(request)
        return self.approval


class ActionGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteTaskStore(Path(self.temp.name) / "tasks.sqlite3")
        self.task_id = str(uuid4())
        self.execution_id = str(uuid4())
        self.owner_id = LOCAL_DEVICE_OWNER
        self.auth_ref = f"local-request:{uuid4()}"
        self.fence = 17
        self.operation = "screen_vision"
        task = TaskRecord.create(
            task_id=self.task_id,
            execution_location=ExecutionLocation.DEVICE_BOUND,
            owner_id=self.owner_id,
            fencing_token=self.fence,
            authorization_ref=self.auth_ref,
            steps=(TaskStep("1", self.operation),),
            now=NOW,
        )
        self.adapter = TaskLifecycleAdapter(
            task, store=self.store, execution_id=self.execution_id, clock=lambda: NOW,
        )
        for phase in (
            ExecutionPhase.VALIDATION_STARTED,
            ExecutionPhase.PLAN_VALIDATED,
            ExecutionPhase.EXECUTION_STARTED,
        ):
            self.adapter.on_execution_signal(ExecutionSignal(
                phase, execution_id=self.execution_id, task_id=self.task_id,
            ))
        class TestOnlyScreenApproval:
            def get_approval(_self, request):
                if request.operation != "screen_vision":
                    return None
                return ActionApproval(
                    approval_ref=f"test-approval:{uuid4()}", task_id=request.task_id,
                    operation=request.operation, action_digest=request.action_digest,
                    target_digest=request.target_digest, expires_at=NOW + timedelta(minutes=1),
                )
        self.gateway = LocalActionExecutionGateway(
            self.store, approvals=TestOnlyScreenApproval(), clock=lambda: NOW,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_desktop_approval_is_consumed_and_confirmed_action_is_not_replayed(self):
        from core.approval import DurableApprovalProvider
        from unittest.mock import Mock

        adapter, execution_id = self.new_adapter_for("desktop_media")
        provider = DurableApprovalProvider(self.store, str(uuid4()), decision_source="trusted_desktop_panel")
        confirm = Mock(return_value=True)
        gateway = LocalActionExecutionGateway(self.store, durable_approvals=provider, confirm=confirm)
        params = {"action": "pause", "source": "Spotify.exe"}
        invoke = Mock(return_value=ActionInvocationResult("paused", confirmed=True))
        context = ActionExecutionContext(
            adapter.task.task_id, execution_id, "1", adapter.task.owner_id, adapter.task.fencing_token,
            adapter.task.version, adapter.task.authorization_ref,
        )
        first = gateway.execute(adapter, context, "desktop_media", params, invoke)
        replay = gateway.execute(
            adapter, replace(context, expected_version=adapter.task.version), "desktop_media", params, invoke,
        )
        self.assertEqual(first.action_id, replay.action_id)
        self.assertTrue(replay.reused_existing)
        confirm.assert_called_once()
        invoke.assert_called_once()
        approvals = provider.history(adapter.task.task_id)
        self.assertEqual([row.state for row in approvals], ["CONSUMED"])

    def test_exact_desktop_request_cannot_authorize_other_arguments_or_l3(self):
        for operation in ("desktop_media", "screen_vision"):
            with self.subTest(operation=operation):
                adapter, execution_id = self.new_adapter_for(operation, authorization_ref=f"desktop-request:{uuid4()}")
                context = ActionExecutionContext(
                    adapter.task.task_id, execution_id, "1", adapter.task.owner_id, adapter.task.fencing_token,
                    adapter.task.version, adapter.task.authorization_ref,
                )
                params = {"action": "pause", "source": "Spotify.exe"}
                scope = DesktopCommandAuthorization(
                    context.task_id, context.execution_id, context.step_id, context.authorization_ref,
                    LocalActionExecutionGateway.request_digest(operation, params),
                )
                gateway = LocalActionExecutionGateway(self.store, owner_command=scope)
                invoked = []

                def invoke():
                    invoked.append(True)
                    return ActionInvocationResult("paused", True)

                with self.assertRaisesRegex(ActionRejected, "does not match"):
                    gateway.execute(adapter, context, operation, {**params, "source": "Other.exe"}, invoke)
                if operation == "screen_vision":
                    with self.assertRaisesRegex(ActionRejected, "high-risk"):
                        gateway.execute(adapter, context, operation, params, invoke)
                    self.assertEqual(invoked, [])
                else:
                    result = gateway.execute(adapter, context, operation, params, invoke)
                    self.assertTrue(result.invoked)
                    self.assertEqual(invoked, [True])
                    self.assertIsNone(self.store.get_external_action(context.task_id, result.action_id).approval_ref)

    def context(self, **changes):
        return ActionExecutionContext(
            task_id=self.task_id,
            execution_id=self.execution_id,
            step_id="1",
            owner_id=self.owner_id,
            fencing_token=self.fence,
            expected_version=self.adapter.task.version,
            authorization_ref=self.auth_ref,
            **changes,
        )

    def execute_read(self, params=None, gateway=None, invoke=None, context=None):
        return (gateway or self.gateway).execute(
            self.adapter,
            context or self.context(),
            self.operation,
            params or {"question": "read current window"},
            invoke or (lambda: ActionInvocationResult("safe result", confirmed=True)),
        )

    def authorize_volume(self, params, task_id=None):
        digest = TrustedActionRegistry().classify("set_volume_precise", params)
        self.assertEqual(digest.value, "REVERSIBLE")
        action_digest = LocalActionExecutionGateway.request_digest("set_volume_precise", params)
        approval = ActionApproval(
            approval_ref=f"approval:{uuid4()}", task_id=task_id or self.task_id,
            operation="set_volume_precise", action_digest=action_digest,
            target_digest=action_digest, expires_at=NOW + timedelta(minutes=2),
        )
        return FixedApprovalProvider(approval)

    def new_adapter_for(self, operation, *, state=TaskState.RUNNING, authorization_ref=None):
        task = TaskRecord.create(
            task_id=str(uuid4()), execution_location=ExecutionLocation.DEVICE_BOUND,
            owner_id=self.owner_id, fencing_token=self.fence,
            authorization_ref=authorization_ref or f"local-request:{uuid4()}",
            steps=(TaskStep("1", operation),), now=NOW,
        )
        execution_id = str(uuid4())
        adapter = TaskLifecycleAdapter(task, store=self.store, execution_id=execution_id, clock=lambda: NOW)
        for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED):
            adapter.on_execution_signal(ExecutionSignal(phase, execution_id=execution_id, task_id=task.task_id))
        if state == TaskState.RUNNING:
            adapter.on_execution_signal(ExecutionSignal(
                ExecutionPhase.EXECUTION_STARTED, execution_id=execution_id, task_id=task.task_id,
            ))
        return adapter, execution_id

    def test_test_approved_data_disclosure_is_durably_confirmed(self):
        called = []
        result = self.execute_read(invoke=lambda: called.append(True) or ActionInvocationResult("read", True))
        self.assertEqual(called, [True])
        self.assertTrue(result.invoked)
        self.assertEqual(result.status, SideEffectStatus.CONFIRMED)
        action = self.store.get_external_action(self.task_id, result.action_id)
        self.assertEqual(action.action_classification.value, "DATA_DISCLOSURE")
        self.assertTrue(action.required)
        self.assertEqual(action.authorization_decision, "AUTHORIZED")
        self.assertIsNotNone(action.execution_id)

    def test_unknown_and_unregistered_actions_fail_closed(self):
        self.operation = "run_command"
        self.adapter = self._adapter_for_operation("run_command")
        called = []
        with self.assertRaises(ActionRejected):
            self.execute_read(
                params={"command": "Get-Process"},
                invoke=lambda: called.append(True) or ActionInvocationResult("unsafe", True),
            )
        self.assertEqual(called, [])

    def test_data_disclosure_requires_scoped_approval(self):
        for operation, params in (
            ("web_search", {"query": "private question"}),
            ("screen_vision", {"question": "read this window"}),
            ("clipboard", {"action": "read"}),
            ("ui_control", {"action": "get_text", "target": "email"}),
        ):
            self.assertEqual(
                TrustedActionRegistry().classify(operation, params),
                ActionClassification.DATA_DISCLOSURE,
            )
        called = []
        with self.assertRaises(ActionRejected):
            LocalActionExecutionGateway(self.store, clock=lambda: NOW).execute(
                self.adapter, self.context(), self.operation,
                {"question": "read this window"},
                lambda: called.append(True) or ActionInvocationResult("secret", True),
            )
        self.assertEqual(called, [])
        self.assertEqual(self.store.list_external_actions(self.task_id), ())

    def _adapter_for_operation(self, operation):
        self.task_id = str(uuid4())
        self.execution_id = str(uuid4())
        self.auth_ref = f"local-request:{uuid4()}"
        task = TaskRecord.create(
            task_id=self.task_id, execution_location=ExecutionLocation.DEVICE_BOUND,
            owner_id=self.owner_id, fencing_token=self.fence,
            authorization_ref=self.auth_ref, steps=(TaskStep("1", operation),), now=NOW,
        )
        adapter = TaskLifecycleAdapter(task, store=self.store, execution_id=self.execution_id, clock=lambda: NOW)
        for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                      ExecutionPhase.EXECUTION_STARTED):
            adapter.on_execution_signal(ExecutionSignal(phase, execution_id=self.execution_id, task_id=self.task_id))
        return adapter

    def test_owner_fence_and_version_mismatches_are_rejected_before_invocation(self):
        called = []
        for context in (
            replace(self.context(), owner_id="other-worker"),
            replace(self.context(), fencing_token=self.fence + 1),
            replace(self.context(), expected_version=self.adapter.task.version - 1),
            replace(self.context(), authorization_ref=f"local-request:{uuid4()}"),
        ):
            with self.subTest(context=context), self.assertRaises(ActionRejected):
                self.execute_read(context=context, invoke=lambda: called.append(True))
        self.assertEqual(called, [])
        self.assertEqual(self.store.list_external_actions(self.task_id), ())

    def test_declared_step_waits_for_durable_dependency_confirmation(self):
        task_id = str(uuid4())
        execution_id = str(uuid4())
        authorization_ref = f"local-request:{uuid4()}"
        task = TaskRecord.create(
            task_id=task_id, execution_location=ExecutionLocation.DEVICE_BOUND,
            owner_id=self.owner_id, fencing_token=self.fence,
            authorization_ref=authorization_ref,
            steps=(TaskStep("1", "screen_vision"), TaskStep("2", "screen_vision", ("1",))),
            now=NOW,
        )
        adapter = TaskLifecycleAdapter(task, store=self.store, execution_id=execution_id, clock=lambda: NOW)
        for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                      ExecutionPhase.EXECUTION_STARTED):
            adapter.on_execution_signal(ExecutionSignal(phase, execution_id=execution_id, task_id=task_id))
        context = ActionExecutionContext(
            task_id=task_id, execution_id=execution_id, step_id="2",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=adapter.task.version, authorization_ref=authorization_ref,
        )
        called = []
        with self.assertRaises(ActionRejected):
            self.gateway.execute(adapter, context, "screen_vision", {"question": "read"},
                                 lambda: called.append(True))
        self.assertEqual(called, [])
        self.assertEqual(self.store.list_external_actions(task_id), ())

    def test_task_must_be_active_and_step_must_be_declared(self):
        called = []
        bad_context = replace(self.context(), step_id="missing")
        with self.assertRaises(ActionRejected):
            self.execute_read(context=bad_context, invoke=lambda: called.append(True))
        self.adapter.request_cancellation()
        cancelled_context = replace(self.context(), expected_version=self.adapter.task.version)
        with self.assertRaises(ActionRejected):
            self.execute_read(context=cancelled_context, invoke=lambda: called.append(True))
        self.assertEqual(called, [])

    def test_consequential_action_requires_exact_scoped_approval(self):
        adapter, execution_id = self.new_adapter_for("set_volume_precise")
        params = {"level": 37}
        called = []
        gateway = LocalActionExecutionGateway(self.store, clock=lambda: NOW)
        context = ActionExecutionContext(
            task_id=adapter.task.task_id, execution_id=execution_id, step_id="1",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=adapter.task.version, authorization_ref=adapter.task.authorization_ref,
        )
        with self.assertRaises(ActionRejected):
            gateway.execute(adapter, context, "set_volume_precise", params,
                            lambda: called.append(True) or ActionInvocationResult("set", True))
        self.assertEqual(called, [])
        self.assertEqual(self.store.list_external_actions(adapter.task.task_id), ())

    def test_scoped_approval_allows_exact_action_only(self):
        adapter, execution_id = self.new_adapter_for("set_volume_precise")
        params = {"level": 37}
        approvals = self.authorize_volume(params, adapter.task.task_id)
        gateway = LocalActionExecutionGateway(self.store, approvals=approvals, clock=lambda: NOW)
        context = ActionExecutionContext(
            task_id=adapter.task.task_id, execution_id=execution_id, step_id="1",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=adapter.task.version, authorization_ref=adapter.task.authorization_ref,
        )
        result = gateway.execute(adapter, context, "set_volume_precise", params,
                                 lambda: ActionInvocationResult("volume changed", True))
        action = self.store.get_external_action(adapter.task.task_id, result.action_id)
        self.assertEqual(action.status, SideEffectStatus.CONFIRMED)
        self.assertEqual(action.approval_ref, approvals.approval.approval_ref)
        self.assertEqual(action.request_digest, approvals.requests[0].action_digest)

    def test_expired_and_mismatched_approval_are_rejected(self):
        adapter, execution_id = self.new_adapter_for("set_volume_precise")
        params = {"level": 37}
        digest = LocalActionExecutionGateway.request_digest("set_volume_precise", params)
        for approval in (
            ActionApproval(f"approval:{uuid4()}", adapter.task.task_id, "set_volume_precise",
                           digest, digest, NOW - timedelta(seconds=1)),
            ActionApproval(f"approval:{uuid4()}", adapter.task.task_id, "set_volume_precise",
                           "0" * 64, "0" * 64, NOW + timedelta(minutes=2)),
        ):
            gateway = LocalActionExecutionGateway(
                self.store, approvals=FixedApprovalProvider(approval), clock=lambda: NOW,
            )
            context = ActionExecutionContext(
                task_id=adapter.task.task_id, execution_id=execution_id, step_id="1",
                owner_id=self.owner_id, fencing_token=self.fence,
                expected_version=adapter.task.version, authorization_ref=adapter.task.authorization_ref,
            )
            with self.assertRaises(ActionRejected):
                gateway.execute(adapter, context, "set_volume_precise", params,
                                lambda: self.fail("mismatched approval invoked action"))

    def test_same_idempotency_key_returns_confirmed_result_without_reinvoking(self):
        called = []
        first = self.execute_read(invoke=lambda: called.append(1) or ActionInvocationResult("result", True))
        second = self.execute_read(context=self.context(), invoke=lambda: called.append(2))
        self.assertEqual(called, [1])
        self.assertTrue(second.reused_existing)
        self.assertFalse(second.invoked)
        self.assertEqual(second.value, "result")
        self.assertEqual(first.action_id, second.action_id)

    def test_conflicting_digest_and_unresolved_action_never_reinvoke(self):
        called = []
        self.execute_read(invoke=lambda: called.append(1) or ActionInvocationResult("result", True))
        with self.assertRaises(IdempotencyConflict):
            self.execute_read(params={"question": "different request"}, invoke=lambda: called.append(2))
        self.assertEqual(called, [1])

        other, execution_id = self.new_adapter_for("set_volume_precise")
        params = {"level": 37}
        gateway = LocalActionExecutionGateway(
            self.store, approvals=self.authorize_volume(params, other.task.task_id), clock=lambda: NOW,
        )
        context = ActionExecutionContext(
            task_id=other.task.task_id, execution_id=execution_id, step_id="1",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=other.task.version, authorization_ref=other.task.authorization_ref,
        )
        with self.assertRaises(ActionExecutionUncertain):
            gateway.execute(other, context, "set_volume_precise", params,
                            lambda: (_ for _ in ()).throw(RuntimeError("after dispatch")))
        context = replace(context, expected_version=other.task.version)
        with self.assertRaises(ActionNeedsReconciliation):
            gateway.execute(other, context, "set_volume_precise", params,
                            lambda: called.append(3))
        record = self.store.list_external_actions(other.task.task_id)[0]
        self.assertEqual(record.status, SideEffectStatus.UNKNOWN_REQUIRES_RECONCILIATION)
        self.assertEqual(called, [1])

    def test_confirmed_action_is_not_replayed_after_gateway_restart(self):
        self.execute_read(invoke=lambda: ActionInvocationResult("first result", True))
        restored = TaskLifecycleAdapter.restore(self.store, self.task_id, clock=lambda: NOW)
        restored.execution_id = self.execution_id
        restarted_gateway = LocalActionExecutionGateway(self.store, clock=lambda: NOW)
        context = ActionExecutionContext(
            task_id=self.task_id, execution_id=self.execution_id, step_id="1",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=restored.task.version, authorization_ref=self.auth_ref,
        )
        called = []
        result = restarted_gateway.execute(
            restored, context, self.operation, {"question": "read current window"},
            lambda: called.append(True),
        )
        self.assertEqual(called, [])
        self.assertTrue(result.reused_existing)
        self.assertIn("not invoked again", result.value)

    def test_persistence_failure_before_dispatch_prevents_tool_call(self):
        called = []
        with patch.object(self.store, "record_external_action", side_effect=TaskStoreError("disk full")):
            with self.assertRaises(TaskStoreError):
                self.execute_read(invoke=lambda: called.append(True))
        self.assertEqual(called, [])
        self.assertEqual(self.adapter.tracking_status.value, "PERSISTENCE_UNCERTAIN")

    def test_confirmation_persistence_failure_leaves_in_flight_and_blocks_replay(self):
        adapter, execution_id = self.new_adapter_for("set_volume_precise")
        params = {"level": 42}
        gateway = LocalActionExecutionGateway(
            self.store, approvals=self.authorize_volume(params, adapter.task.task_id),
            clock=lambda: NOW,
        )
        context = ActionExecutionContext(
            task_id=adapter.task.task_id, execution_id=execution_id, step_id="1",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=adapter.task.version, authorization_ref=adapter.task.authorization_ref,
        )
        called = []
        original = self.store.record_external_action
        count = 0

        def fail_confirmation(action, *, expected_version):
            nonlocal count
            count += 1
            if count == 3:
                raise TaskStoreError("controlled confirmation write failure")
            return original(action, expected_version=expected_version)

        with patch.object(self.store, "record_external_action", side_effect=fail_confirmation):
            with self.assertRaises(ActionExecutionUncertain):
                gateway.execute(
                    adapter, context, "set_volume_precise", params,
                    lambda: called.append(True) or ActionInvocationResult("changed", True),
                )
        self.assertEqual(called, [True])
        action = self.store.list_external_actions(adapter.task.task_id)[0]
        self.assertEqual(action.status, SideEffectStatus.IN_FLIGHT)
        self.assertTrue(action.required)
        self.assertEqual(adapter.tracking_status.value, "PERSISTENCE_UNCERTAIN")

    def test_reconciliation_records_explicit_evidence_without_finishing_parent_task(self):
        adapter, execution_id = self.new_adapter_for("set_volume_precise")
        params = {"level": 37}
        gateway = LocalActionExecutionGateway(
            self.store, approvals=self.authorize_volume(params, adapter.task.task_id), clock=lambda: NOW,
        )
        context = ActionExecutionContext(
            task_id=adapter.task.task_id, execution_id=execution_id, step_id="1",
            owner_id=self.owner_id, fencing_token=self.fence,
            expected_version=adapter.task.version, authorization_ref=adapter.task.authorization_ref,
        )
        with self.assertRaises(ActionExecutionUncertain):
            gateway.execute(adapter, context, "set_volume_precise", params,
                            lambda: (_ for _ in ()).throw(TimeoutError("lost response")))
        action = self.store.list_external_actions(adapter.task.task_id)[0]
        from core.execution_outcome import ExecutionStatus, VerificationStatus
        outcome_now = NOW + timedelta(seconds=1)
        adapter._clock = lambda: outcome_now
        adapter.mark_outcome_unavailable()
        self.assertEqual(adapter.task.lifecycle_state, TaskState.RECONCILIATION_REQUIRED)
        context = replace(context, expected_version=adapter.task.version)
        reconciled = gateway.reconcile(
            adapter, context, action.action_id,
            outcome=ReconciliationOutcome.CONFIRMED_NOT_PERFORMED,
            evidence_ref=f"evidence:{uuid4()}",
        )
        self.assertEqual(reconciled.status, SideEffectStatus.RECONCILED)
        self.assertEqual(reconciled.reconciliation_outcome, "CONFIRMED_NOT_PERFORMED")
        self.assertEqual(reconciled.reconciled_by, self.owner_id)
        self.assertIsNotNone(reconciled.reconciled_at)
        self.assertEqual(adapter.task.lifecycle_state, TaskState.RECONCILIATION_REQUIRED)


class GatewayApplicationIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Importing the Engine no longer requires the optional audio driver.
        cls.engine_module = importlib.import_module("core.engine")

    def test_direct_engine_action_entrypoint_uses_gateway(self):
        class UI:
            def set_state(self, *_args):
                pass

        engine = self.engine_module.JarvisEngine.__new__(self.engine_module.JarvisEngine)
        engine.ui = UI()
        called = []
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch.object(engine, "_dispatch_tool_local", return_value=ActionInvocationResult("safe", True)) as dispatch:
                result = engine._execute_tool_local("run_command", {"command": "echo unsafe"})
        dispatch.assert_not_called()
        self.assertIn("classification is UNKNOWN", result)
        self.assertEqual(called, [])

    def test_real_executor_graph_routes_leaf_call_through_gateway(self):
        from core.execution_outcome import ExecutionStatus
        from core.task_contract import TaskState

        class UI:
            def set_state(self, *_args):
                pass

        class Validation:
            success = True
            confidence = 1.0
            failure_type = types.SimpleNamespace(value="none")
            verification_method = "controlled-test"
            detail = "controlled verification"

            def to_result_string(self):
                return ""

            def to_dict(self):
                return {"success": True, "verification_method": self.verification_method}

        class ValidatorStub:
            def snapshot_before(self, _tool):
                return {}

            def verify(self, *_args):
                return Validation()

        plan = {"goal": "read-only gateway integration", "steps": [{
            "step": 1, "tool": "web_search", "parameters": {"query": "controlled test"},
        }]}
        engine = self.engine_module.JarvisEngine.__new__(self.engine_module.JarvisEngine)
        engine.ui = UI()
        adapters = []
        from core.task_lifecycle_adapter import TaskLifecycleAdapter as Adapter

        class CapturingAdapter(Adapter):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                if kwargs.get("store") is not None:
                    adapters.append(self)

        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch("core.world_state.get_world_state", return_value=None), \
                    patch("core.validator.Validator", ValidatorStub), \
                    patch("core.app_profiles.match_workflow", return_value=plan), \
                    patch("core.engine.get_cached_workflow", return_value=None), \
                    patch("core.engine.web_search", return_value="controlled result"), \
                    patch("core.engine.save_workflow"), \
                    patch("core.engine._get_flogger", return_value=None), \
                    patch("core.events.get_bus", return_value=None), \
                    patch("core.task_lifecycle_adapter.TaskLifecycleAdapter", CapturingAdapter):
                result = engine._execute_tool_local("agent_task", {"goal": plan["goal"]})
            self.assertEqual(len(adapters), 1)
            task = store.get_task(adapters[0].task.task_id)
            actions = store.list_external_actions(task.task_id)
        self.assertNotIn("Completed all 1 steps", result)
        self.assertNotEqual(task.lifecycle_state, TaskState.SUCCEEDED)
        self.assertEqual(actions, ())
        self.assertNotEqual(task.lifecycle_state, TaskState.SUCCEEDED)

    def test_consequential_plan_and_nested_fallback_are_rejected_before_dispatch(self):
        class UI:
            def set_state(self, *_args):
                pass

        class Validation:
            success = False
            confidence = 0.0
            failure_type = types.SimpleNamespace(value="unknown")
            verification_method = "controlled-test"
            detail = "not executed"

            def to_result_string(self):
                return ""

            def to_dict(self):
                return {"success": False}

        class ValidatorStub:
            def snapshot_before(self, _tool):
                return {}

            def verify(self, *_args):
                return Validation()

        plan = {"goal": "open a local app", "steps": [{
            "step": 1, "tool": "open_app", "parameters": {"app_name": "notepad"},
        }]}
        engine = self.engine_module.JarvisEngine.__new__(self.engine_module.JarvisEngine)
        engine.ui = UI()
        from core.task_lifecycle_adapter import TaskLifecycleAdapter as Adapter
        adapters = []

        class CapturingAdapter(Adapter):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                if kwargs.get("store") is not None:
                    adapters.append(self)

        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            with patch("core.task_store.get_default_task_store", return_value=store), \
                    patch("core.world_state.get_world_state", return_value=None), \
                    patch("core.validator.Validator", ValidatorStub), \
                    patch("core.app_profiles.match_workflow", return_value=plan), \
                    patch("core.engine.get_cached_workflow", return_value=None), \
                    patch.object(engine, "_dispatch_tool_local", wraps=engine._dispatch_tool_local) as dispatch, \
                    patch("core.engine.save_workflow"), \
                    patch("core.engine._get_flogger", return_value=None), \
                    patch("core.events.get_bus", return_value=None), \
                    patch("core.task_lifecycle_adapter.TaskLifecycleAdapter", CapturingAdapter):
                result = engine._execute_tool_local("agent_task", {"goal": plan["goal"]})
            task = store.get_task(adapters[0].task.task_id)
            actions = store.list_external_actions(task.task_id)
        self.assertFalse(any(call.args[0] == "open_app" for call in dispatch.call_args_list))
        self.assertEqual(actions, ())
        self.assertEqual(task.lifecycle_state, TaskState.NEEDS_USER)
        self.assertIn("unavailable", result.lower())

    def test_standalone_automation_engine_refuses_direct_bypass_without_gateway(self):
        from core.automation import AutomationEngine

        class Bus:
            def emit(self, *_args, **_kwargs):
                return True

        automation = AutomationEngine(bus=Bus())
        with patch.object(automation, "_open_app") as handler:
            result = automation.execute({"action": "open_app", "target": "notepad"})
        self.assertFalse(result["success"])
        self.assertIn("Gateway is required", result["result"])
        handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
