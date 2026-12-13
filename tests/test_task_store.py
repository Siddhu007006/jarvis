from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
from core.task_contract import (
    ActionClassification,
    TaskRecord,
    TaskState,
    TaskStep,
    TaskVersionConflict,
)
from core.task_lifecycle_adapter import TaskLifecycleAdapter, TaskTrackingStatus
from core.task_store import (
    ArtifactManifest,
    CheckpointRecord,
    DuplicateTaskError,
    ExternalActionRecord,
    ExecutionAttemptStatus,
    SQLiteTaskStore,
    SafeFailureCategory,
    TaskStoreCorruptionError,
    TaskStoreError,
    UnsupportedSchemaVersion,
)
from core.task_contract import SideEffectStatus


NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def make_task(*, task_id: str | None = None, parent_task_id: str | None = None) -> TaskRecord:
    return TaskRecord.create(
        task_id=task_id,
        parent_task_id=parent_task_id,
        steps=(TaskStep("1", "web_search", action_classification=ActionClassification.READ_ONLY),),
        now=NOW,
    )


def successful_outcome(task: TaskRecord, *, execution_id: str | None = None) -> ExecutionOutcome:
    return ExecutionOutcome(
        status=ExecutionStatus.SUCCEEDED,
        summary="sensitive summary that must not be persisted",
        steps=(StepExecutionOutcome(
            "step_1", "web_search", StepExecutionStatus.COMPLETED, 1, True,
            failure_code="private exception text must be reduced", duration_seconds=0.25,
        ),),
        verification_status=VerificationStatus.PASSED,
        plan_validated=True,
        execution_started=True,
        execution_stopped=True,
        cancellation_requested=False,
        failure_code=None,
        started_at=NOW,
        finished_at=NOW + timedelta(seconds=1),
        duration_seconds=1.0,
        execution_id=execution_id or str(uuid4()),
        task_id=task.task_id,
    )


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "tasks.sqlite3"
        self.store = SQLiteTaskStore(self.db_path)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_create_retrieve_reopen_and_restore_lifecycle_history(self):
        task = make_task()
        writer = subprocess.run(
            [sys.executable, "-c", (
                "import sys; from datetime import datetime,timezone; from core.task_store import SQLiteTaskStore; "
                "from core.task_contract import TaskRecord,TaskState,TaskStep; "
                "from core.execution_outcome import ExecutionPhase,ExecutionSignal; "
                "from core.task_lifecycle_adapter import TaskLifecycleAdapter; from uuid import uuid4; "
                "now=datetime(2026,11,29,12,0,tzinfo=timezone.utc); "
                "t=TaskRecord.create(task_id=sys.argv[2],steps=(TaskStep('1','web_search'),),now=now); "
                "s=SQLiteTaskStore(sys.argv[1]); e=str(uuid4()); "
                "a=TaskLifecycleAdapter(t,store=s,execution_id=e,clock=lambda:now); "
                "[a.on_execution_signal(ExecutionSignal(p,execution_id=e,task_id=t.task_id)) for p in "
                "(ExecutionPhase.VALIDATION_STARTED,ExecutionPhase.PLAN_VALIDATED,ExecutionPhase.EXECUTION_STARTED)]"
            ), str(self.db_path), task.task_id],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        self.assertEqual(writer.returncode, 0)

        child = subprocess.run(
            [sys.executable, "-c", (
                "import json,sys; from core.task_store import SQLiteTaskStore; "
                "from core.task_lifecycle_adapter import TaskLifecycleAdapter; "
                "s=SQLiteTaskStore(sys.argv[1]); a=TaskLifecycleAdapter.restore(s,sys.argv[2]); "
                "print(json.dumps({'state':a.task.lifecycle_state.value,'version':a.task.version," 
                "'transitions':len(a.task.transitions),'tracking':s.get_task_tracking_status(sys.argv[2])}))"
            ), str(self.db_path), task.task_id],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        self.assertIn('"state": "RUNNING"', child.stdout)
        self.assertIn('"version": 3', child.stdout)
        self.assertIn('"transitions": 3', child.stdout)
        self.assertIn('"tracking": "TRACKED"', child.stdout)
        restored = self.store.get_task(task.task_id)
        self.assertEqual(restored.lifecycle_state, TaskState.RUNNING)
        self.assertEqual(len(restored.transitions), 3)
        attempts = self.store.list_execution_attempts(task.task_id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].status, ExecutionAttemptStatus.RUNNING)

    def test_stale_version_rejected_and_task_creation_is_idempotent_only_for_equal_record(self):
        task = make_task()
        self.store.create_task(task)
        self.assertEqual(self.store.create_task(task), task)
        changed = task.transition_to(TaskState.VALIDATING, expected_version=0, reason_code="validation_started", now=NOW)
        self.store.update_task(changed, expected_version=0)
        with self.assertRaises(TaskVersionConflict):
            self.store.update_task(changed, expected_version=0)
        conflicting = make_task(task_id=task.task_id)
        conflicting = conflicting.transition_to(
            TaskState.VALIDATING, expected_version=0, reason_code="other_transition", now=NOW,
        )
        with self.assertRaises(DuplicateTaskError):
            self.store.create_task(conflicting)

    def test_parent_child_relationship_is_atomic_and_reconstructed(self):
        parent = make_task()
        child = make_task(parent_task_id=parent.task_id)
        self.store.create_task(parent)
        self.store.create_task(child)
        restored_parent = self.store.get_task(parent.task_id)
        restored_child = self.store.get_task(child.task_id)
        self.assertEqual(restored_parent.child_task_ids, (child.task_id,))
        self.assertEqual(restored_child.parent_task_id, parent.task_id)
        self.assertEqual(restored_parent.version, 1)

    def test_adapter_persists_execution_and_step_records_without_content(self):
        task = make_task()
        execution_id = str(uuid4())
        adapter = TaskLifecycleAdapter(task, store=self.store, execution_id=execution_id, clock=lambda: NOW)
        for phase in (
            ExecutionPhase.VALIDATION_STARTED,
            ExecutionPhase.PLAN_VALIDATED,
            ExecutionPhase.EXECUTION_STARTED,
        ):
            adapter.on_execution_signal(ExecutionSignal(phase, execution_id=execution_id, task_id=task.task_id))
        outcome = successful_outcome(task, execution_id=execution_id)
        adapter.on_execution_signal(ExecutionSignal(
            ExecutionPhase.EXECUTION_FINISHED, outcome=outcome,
            execution_id=execution_id, task_id=task.task_id,
        ))

        restored = self.store.get_stored_task(task.task_id)
        self.assertEqual(restored.task.lifecycle_state, TaskState.SUCCEEDED)
        self.assertEqual(restored.verification_status, VerificationStatus.PASSED)
        self.assertEqual(adapter.tracking_status, TaskTrackingStatus.TRACKED)
        attempts = self.store.list_execution_attempts(task.task_id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].status, ExecutionAttemptStatus.SUCCEEDED)
        self.assertEqual(attempts[0].failure_category, SafeFailureCategory.NONE)
        steps = self.store.list_step_records(execution_id)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].attempt_count, 1)
        self.assertEqual(steps[0].verification_status, VerificationStatus.PASSED)
        self.assertEqual(steps[0].failure_category, SafeFailureCategory.UNKNOWN)
        metadata_connection = sqlite3.connect(self.db_path)
        stored_json = metadata_connection.execute(
            "SELECT record_json FROM tasks WHERE task_id=?", (task.task_id,),
        ).fetchone()[0]
        metadata_connection.close()
        self.assertNotIn("sensitive summary", stored_json)
        self.assertNotIn("private exception text", stored_json)

    def test_final_state_outcome_and_step_writes_roll_back_together(self):
        task = make_task()
        execution_id = str(uuid4())
        adapter = TaskLifecycleAdapter(task, store=self.store, execution_id=execution_id, clock=lambda: NOW)
        for phase in (
            ExecutionPhase.VALIDATION_STARTED,
            ExecutionPhase.PLAN_VALIDATED,
            ExecutionPhase.EXECUTION_STARTED,
        ):
            adapter.on_execution_signal(ExecutionSignal(phase, execution_id=execution_id, task_id=task.task_id))
        before = self.store.get_task(task.task_id)
        connection = sqlite3.connect(self.db_path)
        connection.execute("""CREATE TRIGGER force_step_insert_failure BEFORE INSERT ON step_records
            BEGIN SELECT RAISE(ABORT, 'controlled rollback'); END""")
        connection.commit()
        connection.close()

        with self.assertRaises(TaskStoreError):
            adapter.on_execution_signal(ExecutionSignal(
                ExecutionPhase.EXECUTION_FINISHED,
                outcome=successful_outcome(task, execution_id=execution_id),
                execution_id=execution_id,
                task_id=task.task_id,
            ))
        after = self.store.get_task(task.task_id)
        attempt = self.store.list_execution_attempts(task.task_id)[0]
        self.assertEqual(after.version, before.version)
        self.assertEqual(after.lifecycle_state, TaskState.RUNNING)
        self.assertIsNone(attempt.ended_at)
        self.assertEqual(attempt.status, ExecutionAttemptStatus.RUNNING)
        self.assertEqual(adapter.tracking_status, TaskTrackingStatus.PERSISTENCE_UNCERTAIN)

    def test_checkpoint_and_artifact_manifest_metadata_round_trip(self):
        task = make_task()
        self.store.create_task(task)
        manifest = ArtifactManifest(
            artifact_id="artifact-1", task_id=task.task_id,
            content_sha256="a" * 64, size_bytes=120,
            media_type="application/json", storage_ref="artifact-store:opaque-1",
            readiness_state="READY", access_policy_ref="policy-1",
            retention_metadata={"retention_class": "short"},
        )
        self.store.record_artifact_manifest(manifest)
        checkpoint = CheckpointRecord(
            checkpoint_id="checkpoint-1", task_id=task.task_id, task_version=1,
            safe_boundary="step_boundary", completed_step_refs=("1",), contract_version=1,
            compatibility_version="jarvis-task-v1", artifact_manifest_refs=("artifact-1",),
            created_at=NOW + timedelta(seconds=1),
        )
        updated = self.store.publish_checkpoint(task.task_id, expected_version=0, checkpoint=checkpoint)
        self.assertEqual(updated.checkpoint_ref.artifact_id, "checkpoint-1")
        self.assertEqual(self.store.get_latest_checkpoint(task.task_id), checkpoint)
        self.assertEqual(self.store.get_artifact_manifest("artifact-1"), manifest)
        self.assertEqual(self.store.list_incomplete_tasks()[0].task_id, task.task_id)

    def test_external_action_metadata_and_reconciliation_state_round_trip(self):
        task = make_task()
        self.store.create_task(task)
        prepared = ExternalActionRecord(
            action_id="action-1", task_id=task.task_id, step_id="1",
            idempotency_key="idem-1", action_classification=ActionClassification.EXTERNAL_SIDE_EFFECT,
            status=SideEffectStatus.PREPARED, request_digest="b" * 64,
            result_ref=None, reconciliation_status="PENDING", required=True,
            updated_at=NOW + timedelta(seconds=1),
        )
        updated = self.store.record_external_action(prepared, expected_version=0)
        self.assertEqual(updated.version, 1)
        action = ExternalActionRecord(
            **{**prepared.__dict__, "status": SideEffectStatus.IN_FLIGHT,
               "updated_at": NOW + timedelta(seconds=2)},
        )
        updated = self.store.record_external_action(action, expected_version=1)
        self.assertEqual(updated.version, 2)
        self.assertTrue(updated.has_unresolved_required_side_effects)
        self.assertEqual(self.store.list_external_actions(task.task_id), (action,))

    def test_action_ledger_migrates_v1_records_without_losing_them(self):
        task = make_task()
        self.store.create_task(task)
        prepared = ExternalActionRecord(
            action_id="action-migrate", task_id=task.task_id, step_id="1",
            idempotency_key="idem-migrate", action_classification=ActionClassification.IRREVERSIBLE,
            status=SideEffectStatus.PREPARED, request_digest="c" * 64,
            result_ref=None, reconciliation_status="PENDING", required=True,
            updated_at=NOW,
        )
        self.store.record_external_action(prepared, expected_version=0)

        connection = sqlite3.connect(self.db_path)
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("DROP INDEX external_action_idempotency")
        connection.execute("ALTER TABLE external_actions RENAME TO external_actions_v2")
        connection.execute("""CREATE TABLE external_actions (
            task_id TEXT NOT NULL, action_id TEXT NOT NULL, step_id TEXT, idempotency_key TEXT,
            action_classification TEXT NOT NULL, status TEXT NOT NULL, request_digest TEXT,
            result_ref TEXT, reconciliation_status TEXT NOT NULL,
            required INTEGER NOT NULL CHECK(required IN (0,1)), updated_at TEXT NOT NULL,
            PRIMARY KEY(task_id,action_id),
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE,
            FOREIGN KEY(task_id,step_id) REFERENCES task_steps(task_id,step_id)
        )""")
        connection.execute("""INSERT INTO external_actions (
            task_id,action_id,step_id,idempotency_key,action_classification,status,
            request_digest,result_ref,reconciliation_status,required,updated_at
        ) SELECT task_id,action_id,step_id,idempotency_key,action_classification,status,
            request_digest,result_ref,reconciliation_status,required,updated_at
            FROM external_actions_v2""")
        connection.execute("DROP TABLE external_actions_v2")
        connection.execute("CREATE UNIQUE INDEX external_action_idempotency "
                           "ON external_actions(task_id,idempotency_key) WHERE idempotency_key IS NOT NULL")
        connection.execute("PRAGMA user_version=1")
        connection.commit()
        connection.close()

        migrated = SQLiteTaskStore(self.db_path)
        record = migrated.get_external_action(task.task_id, "action-migrate")
        self.assertEqual(record.status, SideEffectStatus.PREPARED)
        self.assertEqual(record.authorization_decision, "UNKNOWN")
        self.assertEqual(record.action_classification, ActionClassification.IRREVERSIBLE)
        self.assertEqual(record.created_at, record.updated_at)
        self.assertEqual(migrated.get_task(task.task_id).version, 1)

    def test_cancellation_request_and_stop_acknowledgement_are_distinct_durable_transitions(self):
        task = make_task()
        self.store.create_task(task)
        adapter = TaskLifecycleAdapter(task, store=self.store, clock=lambda: NOW)
        adapter.on_execution_signal(ExecutionSignal(ExecutionPhase.VALIDATION_STARTED))
        adapter.on_execution_signal(ExecutionSignal(ExecutionPhase.PLAN_VALIDATED))
        requested = adapter.request_cancellation()
        self.assertTrue(requested.cancellation_requested)
        self.assertEqual(requested.lifecycle_state, TaskState.READY)
        self.assertEqual(self.store.get_task(task.task_id).lifecycle_state, TaskState.READY)
        self.assertEqual(adapter.task.transitions[-1].kind.value, "CANCELLATION_REQUESTED")

        cancelled = adapter.acknowledge_cancellation(execution_stopped=True)
        restored = self.store.get_task(task.task_id)
        self.assertEqual(cancelled.lifecycle_state, TaskState.CANCELLED)
        self.assertEqual(restored.lifecycle_state, TaskState.CANCELLED)
        self.assertEqual(restored.transitions[-1].to_state, TaskState.CANCELLED)

    def test_initial_migration_and_future_schema_rejection(self):
        fresh = Path(self.temp.name) / "fresh.sqlite3"
        SQLiteTaskStore(fresh)
        conn = sqlite3.connect(fresh)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
        conn.close()
        future = Path(self.temp.name) / "future.sqlite3"
        conn = sqlite3.connect(future)
        conn.execute("PRAGMA user_version=99")
        conn.close()
        with self.assertRaises(UnsupportedSchemaVersion):
            SQLiteTaskStore(future)

    def test_corrupt_database_fails_safely(self):
        broken = Path(self.temp.name) / "broken.sqlite3"
        broken.write_bytes(b"not an sqlite database")
        with self.assertRaises(TaskStoreCorruptionError):
            SQLiteTaskStore(broken)

    def test_invalid_persisted_contract_is_rejected_without_repair_or_discard(self):
        task = make_task()
        self.store.create_task(task)
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "UPDATE tasks SET record_json=? WHERE task_id=?",
            ('{"contract_version":999}', task.task_id),
        )
        connection.commit()
        connection.close()
        with self.assertRaises(TaskStoreCorruptionError):
            self.store.get_task(task.task_id)

    def test_concurrent_identical_creates_are_safe(self):
        task = make_task()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _index: self.store.create_task(task), range(12)))
        self.assertEqual(results, [task] * 12)
        self.assertEqual(self.store.get_task(task.task_id), task)

    def test_concurrent_stale_updates_commit_only_one_version(self):
        task = make_task()
        self.store.create_task(task)
        candidate = task.transition_to(
            TaskState.VALIDATING, expected_version=0, reason_code="validation_started", now=NOW,
        )

        def update(_index):
            try:
                self.store.update_task(candidate, expected_version=0)
                return "committed"
            except TaskVersionConflict:
                return "stale"

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(update, range(16)))
        self.assertEqual(results.count("committed"), 1)
        self.assertEqual(results.count("stale"), 15)
        self.assertEqual(self.store.get_task(task.task_id).version, 1)

    def test_storage_path_does_not_allow_ephemeral_memory_database(self):
        with self.assertRaises(ValueError):
            SQLiteTaskStore(":memory:")
        with self.assertRaises(ValueError):
            ArtifactManifest(
                artifact_id="artifact-path", task_id=str(uuid4()), content_sha256=None,
                size_bytes=None, media_type="application/octet-stream",
                storage_ref="C:/Users/person/private.bin", readiness_state="READY",
                access_policy_ref="policy-1",
            )


if __name__ == "__main__":
    unittest.main()
