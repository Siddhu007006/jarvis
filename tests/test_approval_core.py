from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from core.approval import (
    ApprovalDecision, ApprovalDecisionType, ApprovalRequest, ApprovalState,
    DurableApprovalProvider,
)
from core.task_contract import ActionClassification, ExecutionLocation, TaskRecord, TaskStep, SideEffectStatus
from core.task_store import ExternalActionRecord, SQLiteTaskStore, TaskStoreError


class ApprovalCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "tasks.sqlite3"
        self.store = SQLiteTaskStore(self.db)
        self.session = f"session-{uuid4().hex}"
        self.provider = DurableApprovalProvider(self.store, self.session)
        self.task_id, self.execution_id = str(uuid4()), str(uuid4())
        self.auth = f"local-request:{uuid4()}"
        self.task = TaskRecord.create(
            task_id=self.task_id, execution_location=ExecutionLocation.DEVICE_BOUND,
            owner_id="local-device", fencing_token=17, authorization_ref=self.auth,
            steps=(TaskStep("1", "set_volume_precise"),),
        )
        self.task = self.store.create_task(self.task)
        from core.task_lifecycle_adapter import TaskLifecycleAdapter
        from core.execution_outcome import ExecutionPhase, ExecutionSignal
        adapter = TaskLifecycleAdapter(self.task, store=self.store, execution_id=self.execution_id)
        for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                      ExecutionPhase.EXECUTION_STARTED):
            adapter.on_execution_signal(ExecutionSignal(phase, execution_id=self.execution_id, task_id=self.task_id))
        self.task = adapter.task
        self.adapter = adapter
        self.request = self.make_request()

    def tearDown(self):
        self.temp.cleanup()

    def make_request(self, **changes):
        now = datetime.now(timezone.utc)
        digest, target = ApprovalRequest.digest(
            task_id=self.task_id, step_id="1", execution_id=self.execution_id,
            action_id=f"act-{uuid4().hex}", operation="set_volume_precise",
            classification=ActionClassification.REVERSIBLE,
            arguments={"level": 30}, target={"device": "default-output"}, policy_version="policy-v1",
        )
        values = dict(
            request_id=str(uuid4()), task_id=self.task_id, step_id="1", execution_id=self.execution_id,
            action_id=f"act-{uuid4().hex}", operation="set_volume_precise",
            classification=ActionClassification.REVERSIBLE, request_digest=digest, target_digest=target,
            policy_version="policy-v1", application_session_id=self.session, created_at=now,
            expires_at=now + timedelta(minutes=2), interaction_ref=f"interaction-{uuid4().hex}",
        )
        # Keep the action id in the digest and request identical.
        values["action_id"] = self._digest_action_id(digest, values["action_id"])
        # Recompute with the chosen immutable action ID.
        values["request_digest"], values["target_digest"] = ApprovalRequest.digest(
            task_id=self.task_id, step_id="1", execution_id=self.execution_id,
            action_id=values["action_id"], operation="set_volume_precise",
            classification=ActionClassification.REVERSIBLE, arguments={"level": 30},
            target={"device": "default-output"}, policy_version="policy-v1",
        )
        values.update(changes)
        return ApprovalRequest(**values)

    @staticmethod
    def _digest_action_id(_digest, action_id):
        return action_id

    def approve(self):
        self.provider.create_request(self.request)
        return self.provider.record_decision(ApprovalDecision(
            ApprovalDecisionType.APPROVE, self.request.request_id, self.request.interaction_ref,
        ))

    def action(self):
        now = datetime.now(timezone.utc)
        return ExternalActionRecord(
            action_id=self.request.action_id, task_id=self.task_id, step_id="1",
            idempotency_key=f"idem-{uuid4().hex}", action_classification=ActionClassification.REVERSIBLE,
            status=SideEffectStatus.PREPARED, request_digest=self.request.request_digest, result_ref=None,
            reconciliation_status="PENDING", required=True, updated_at=now,
            execution_id=self.execution_id, authorization_decision="AUTHORIZED",
            approval_ref=self.request.request_id, created_at=now,
        )

    def test_request_and_non_approval_decisions_are_durable(self):
        self.provider.create_request(self.request)
        pending = self.provider.get_pending(self.request.request_id)
        self.assertEqual(pending.state, ApprovalState.PENDING)
        with self.assertRaises(ValueError):
            self.provider.record_decision(ApprovalDecision(
                ApprovalDecisionType.APPROVE, pending.request_id, "different-interaction",
            ))
        for decision in (ApprovalDecisionType.REQUEST_DETAILS, ApprovalDecisionType.AMBIGUOUS):
            still_pending = self.provider.record_decision(ApprovalDecision(
                decision, pending.request_id, pending.interaction_ref,
            ))
            self.assertEqual(still_pending.state, ApprovalState.PENDING)
        denied = self.provider.record_decision(ApprovalDecision(
            ApprovalDecisionType.DENY, pending.request_id, pending.interaction_ref,
        ))
        self.assertEqual(denied.state, ApprovalState.DENIED)
        self.assertEqual(self.provider.history(self.task_id)[0].state, "DENIED")

    def test_expiry_cancellation_revocation_and_modify_invalidate(self):
        self.provider.create_request(self.request)
        with self.assertRaises(ValueError):
            self.provider.record_decision(ApprovalDecision(
                ApprovalDecisionType.MODIFY_PROPOSAL, self.request.request_id, self.request.interaction_ref,
            ))
        other = self.provider.supersede(self.request.request_id, self.make_request())
        self.assertEqual(other.state, ApprovalState.PENDING)
        self.assertEqual(other.supersedes_request_id, self.request.request_id)
        self.assertEqual(self.store.get_approval_request(self.request.request_id).state, "SUPERSEDED")
        other = self.make_request()
        self.provider.create_request(other)
        self.provider.cancel(other.request_id)
        self.assertEqual(self.store.get_approval_request(other.request_id).state, "CANCELLED")
        third = self.make_request()
        self.provider.create_request(third)
        self.provider.revoke(third.request_id)
        self.assertEqual(self.store.get_approval_request(third.request_id).state, "REVOKED")
        expired = self.make_request(expires_at=datetime.now(timezone.utc) + timedelta(seconds=1))
        self.provider.create_request(expired)
        self.assertEqual(self.provider.expire(datetime.now(timezone.utc) + timedelta(seconds=2)), 1)
        self.assertEqual(self.store.get_approval_request(expired.request_id).state, "EXPIRED")

    def test_atomic_consumption_creates_prepared_action_once(self):
        approved = self.approve()
        action = self.action()
        self.store.consume_approval_and_prepare_action(
            self.store.get_approval_request(approved.request_id), action,
            now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version,
            active_session_id=self.session,
        )
        self.assertEqual(self.store.get_approval_request(approved.request_id).state, "CONSUMED")
        self.assertEqual(self.store.get_external_action(self.task_id, action.action_id).status,
                         SideEffectStatus.PREPARED)
        with self.assertRaises(TaskStoreError):
            self.store.consume_approval_and_prepare_action(
                self.store.get_approval_request(approved.request_id), action,
                now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version + 1,
                active_session_id=self.session,
            )

    def test_prepared_insert_failure_rolls_back_approval_consumption(self):
        approved = self.approve()
        action = self.action()
        conn = self.store._connect()
        try:
            conn.execute("CREATE TRIGGER fail_prepare BEFORE INSERT ON external_actions BEGIN SELECT RAISE(ABORT,'injected'); END")
        finally:
            conn.close()
        with self.assertRaises(TaskStoreError):
            self.store.consume_approval_and_prepare_action(
                self.store.get_approval_request(approved.request_id), action,
                now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version,
                active_session_id=self.session,
            )
        self.assertEqual(self.store.get_approval_request(approved.request_id).state, "APPROVED")
        self.assertIsNone(self.store.get_external_action(self.task_id, action.action_id))
        self.assertEqual(self.store.get_task(self.task_id).version, self.adapter.task.version)

    def test_concurrent_consumers_have_single_winner(self):
        approved = self.approve()
        action = self.action()
        def consume():
            try:
                self.store.consume_approval_and_prepare_action(
                    self.store.get_approval_request(approved.request_id), action,
                    now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version,
                    active_session_id=self.session,
                )
                return "consumed"
            except Exception:
                return "rejected"
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: consume(), range(2)))
        self.assertEqual(outcomes.count("consumed"), 1)
        self.assertEqual(outcomes.count("rejected"), 1)
        self.assertEqual(len(self.store.list_external_actions(self.task_id)), 1)

    def test_restart_invalidates_previous_session_and_digest_rejects_non_json(self):
        self.provider.create_request(self.request)
        self.provider.record_decision(ApprovalDecision(
            ApprovalDecisionType.APPROVE, self.request.request_id, self.request.interaction_ref,
        ))
        DurableApprovalProvider(self.store, f"session-{uuid4().hex}")
        self.assertEqual(self.store.get_approval_request(self.request.request_id).state, "CANCELLED")
        with self.assertRaises(ValueError):
            ApprovalRequest.digest(task_id=self.task_id, step_id="1", execution_id=self.execution_id,
                action_id="a", operation="op", classification=ActionClassification.UNKNOWN,
                arguments={"bad": object()}, target={}, policy_version="p")

    def test_digest_target_mismatch_and_expired_approval_cannot_be_consumed(self):
        approved = self.approve()
        action = self.action()
        wrong_digest = replace(action, request_digest="a" * 64)
        with self.assertRaises(TaskStoreError):
            self.store.consume_approval_and_prepare_action(
                self.store.get_approval_request(approved.request_id), wrong_digest,
                now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version,
                active_session_id=self.session,
            )
        audit = self.store.get_approval_request(approved.request_id)
        with self.assertRaises(TaskStoreError):
            self.store.consume_approval_and_prepare_action(
                replace(audit, target_digest="b" * 64), action,
                now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version,
                active_session_id=self.session,
            )
        with self.assertRaises(TaskStoreError):
            self.store.consume_approval_and_prepare_action(
                replace(audit, policy_version="policy-v2"), action,
                now=datetime.now(timezone.utc), expected_task_version=self.adapter.task.version,
                active_session_id=self.session,
            )
        self.assertEqual(self.store.get_approval_request(approved.request_id).state, "APPROVED")
        self.provider.expire(self.request.expires_at + timedelta(seconds=1))
        self.assertEqual(self.store.get_approval_request(approved.request_id).state, "EXPIRED")

    def test_v2_migration_preserves_task_and_action_records(self):
        action = self.action()
        self.adapter.record_external_action(action)
        conn = self.store._connect()
        try:
            conn.execute("DROP TABLE approvals")
            conn.execute("PRAGMA user_version=2")
        finally:
            conn.close()
        reopened = SQLiteTaskStore(self.db)
        self.assertEqual(reopened.get_task(self.task_id).version, self.adapter.task.version)
        self.assertEqual(reopened.get_external_action(self.task_id, action.action_id).status,
                         SideEffectStatus.PREPARED)
        conn = reopened._connect()
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
