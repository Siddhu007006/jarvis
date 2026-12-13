from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.approval import (
    ApprovalDecisionType, ApprovalRequest, ApprovalState, DurableApprovalProvider,
)
from core.task_contract import ActionClassification, ExecutionLocation, TaskRecord, TaskStep
from core.task_store import SQLiteTaskStore
from core.voice_approval import (
    ApprovalInspectionItem, ApprovalPresentation, VoiceApprovalCoordinator,
)


class _Clock:
    def __init__(self):
        self.value = datetime.now(timezone.utc)

    def __call__(self):
        return self.value


class VoiceApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteTaskStore(Path(self.temp.name) / "tasks.sqlite3")
        self.session = f"session-{uuid4().hex}"
        self.provider = DurableApprovalProvider(self.store, self.session)
        self.task_id = str(uuid4())
        self.execution_id = str(uuid4())
        self.task = TaskRecord.create(
            task_id=self.task_id,
            execution_location=ExecutionLocation.DEVICE_BOUND,
            owner_id="local-device",
            fencing_token=9,
            authorization_ref=f"local-request:{uuid4()}",
            steps=(TaskStep("1", "set_volume_precise"),),
        )
        self.task = self.store.create_task(self.task)
        from core.task_lifecycle_adapter import TaskLifecycleAdapter
        from core.execution_outcome import ExecutionPhase, ExecutionSignal
        adapter = TaskLifecycleAdapter(self.task, store=self.store, execution_id=self.execution_id)
        for phase in (ExecutionPhase.VALIDATION_STARTED, ExecutionPhase.PLAN_VALIDATED,
                      ExecutionPhase.EXECUTION_STARTED):
            adapter.on_execution_signal(ExecutionSignal(
                phase, execution_id=self.execution_id, task_id=self.task_id,
            ))
        self.clock = _Clock()
        self.spoken = []
        self.shown = []
        self.presentation = ApprovalPresentation(
            operation_description="Set the output volume to 30 percent",
            target_description="Default audio output",
            impact_summary="The output volume will change.",
            reversible=True,
            information_leaves_device=False,
            detail_text="The output volume changes to 30 percent and can be changed again.",
        )
        self.coordinator = self.make_coordinator()

    def tearDown(self):
        self.temp.cleanup()

    def make_coordinator(self, *, revise_proposal=None):
        return VoiceApprovalCoordinator(
            self.provider,
            speak=self.spoken.append,
            show_details=lambda request, presentation: self.shown.append((request, presentation)) or True,
            revise_proposal=revise_proposal,
            clock=self.clock,
        )

    def make_request(self, *, operation="set_volume_precise", expires_at=None):
        request_id = str(uuid4())
        action_id = f"act-{uuid4().hex}"
        digest, target_digest = ApprovalRequest.digest(
            task_id=self.task_id, step_id="1", execution_id=self.execution_id,
            action_id=action_id, operation=operation,
            classification=ActionClassification.REVERSIBLE,
            arguments={"level": 30}, target={"device": "default-output"},
            policy_version="policy-v1",
        )
        return ApprovalRequest(
            request_id=request_id, task_id=self.task_id, step_id="1",
            execution_id=self.execution_id, action_id=action_id, operation=operation,
            classification=ActionClassification.REVERSIBLE, request_digest=digest,
            target_digest=target_digest, policy_version="policy-v1",
            application_session_id=self.session, created_at=self.clock(),
            expires_at=expires_at or self.clock() + timedelta(minutes=2),
        )

    def begin(self, presentation=None):
        request = self.make_request()
        presentation = (presentation or self.presentation).bind_to(request)
        return self.coordinator.begin(request, presentation)

    def respond(self, request, text, **changes):
        return self.coordinator.handle_recognition(
            text, interaction_ref=request.interaction_ref,
            request_id=request.request_id, asr_reliability=None, **changes,
        )

    def test_announcement_and_exact_spoken_approval_are_durable(self):
        request = self.begin()
        self.assertIn("Set the output volume to 30 percent", self.spoken[0])
        self.assertIn("yes, proceed", self.spoken[0])
        result = self.respond(request, "Yes, proceed.")
        self.assertEqual(result.decision, ApprovalDecisionType.APPROVE)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "APPROVED")
        self.assertIsNone(self.coordinator.active_request_id)

    def test_explicit_denial_records_denied(self):
        request = self.begin()
        result = self.respond(request, "Leave everything as it is.")
        self.assertEqual(result.decision, ApprovalDecisionType.DENY)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "DENIED")

    def test_standalone_yes_is_context_bound_and_no_unrelated_yes_is_accepted(self):
        self.assertFalse(self.coordinator.handle_recognition(
            "yes", interaction_ref=None, request_id=None, asr_reliability=None,
        ).handled)
        request = self.begin()
        result = self.respond(request, "yes")
        self.assertEqual(result.decision, ApprovalDecisionType.APPROVE)

    def test_action_phrase_only_approves_when_exact_phrase_is_bound_to_proposal(self):
        presentation = replace(self.presentation, exact_approval_phrases=("Move these files to Recycle Bin",))
        request = self.begin(presentation)
        result = self.respond(request, "Move these files to recycle bin.")
        self.assertEqual(result.decision, ApprovalDecisionType.APPROVE)

        second = self.begin()
        result = self.respond(second, "Move these files to Recycle Bin")
        self.assertEqual(result.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        self.assertEqual(self.store.get_approval_request(second.request_id).state, "CANCELLED")
        self.coordinator.cancel_all()

    def test_unknown_classification_is_not_eligible_for_voice_approval(self):
        request = self.make_request()
        request = replace(request, classification=ActionClassification.UNKNOWN)
        with self.assertRaises(PermissionError):
            self.coordinator.begin(request, self.presentation.bind_to(request))

    def test_presentation_cannot_be_reused_for_another_request_or_target(self):
        request = self.make_request()
        other = self.make_request()
        with self.assertRaises(ValueError):
            self.coordinator.begin(request, self.presentation.bind_to(other))
        created = self.coordinator.begin(request, self.presentation.bind_to(request))
        self.assertEqual(created.request_id, request.request_id)
        self.coordinator.cancel_all()

    def test_show_me_opens_inspection_without_deciding(self):
        request = self.begin()
        result = self.respond(request, "Show me the files")
        self.assertEqual(result.decision, ApprovalDecisionType.REQUEST_DETAILS)
        self.assertEqual(len(self.shown), 1)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "PENDING")
        self.assertIn("remains pending", self.spoken[-1])

    def test_inspection_failure_keeps_request_pending_and_reports_unavailable(self):
        def fail_to_open(_request, _presentation):
            raise RuntimeError("UI is closing")
        coordinator = VoiceApprovalCoordinator(
            self.provider, speak=self.spoken.append, show_details=fail_to_open, clock=self.clock,
        )
        request = self.make_request()
        request = coordinator.begin(request, self.presentation.bind_to(request))
        result = coordinator.handle_recognition(
            "show me", interaction_ref=request.interaction_ref, request_id=request.request_id,
        )
        self.assertEqual(result.decision, ApprovalDecisionType.REQUEST_DETAILS)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "PENDING")
        self.assertIn("unavailable", self.spoken[-1].lower())
        coordinator.cancel_all()

    def test_announcement_failure_cancels_persisted_request(self):
        def fail_to_speak(_text):
            raise RuntimeError("TTS unavailable")
        coordinator = VoiceApprovalCoordinator(
            self.provider, speak=fail_to_speak, clock=self.clock,
        )
        request = self.make_request()
        with self.assertRaises(RuntimeError):
            coordinator.begin(request, self.presentation.bind_to(request))
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "CANCELLED")

    def test_ambiguous_wrong_request_and_stale_interaction_do_not_authorize(self):
        request = self.begin()
        ambiguous = self.respond(request, "Maybe")
        self.assertEqual(ambiguous.decision, ApprovalDecisionType.AMBIGUOUS)
        wrong_request = self.coordinator.handle_recognition(
            "yes", interaction_ref=request.interaction_ref, request_id=str(uuid4()),
        )
        wrong_interaction = self.coordinator.handle_recognition(
            "yes", interaction_ref="old-interaction", request_id=request.request_id,
        )
        self.assertFalse(wrong_request.handled)
        self.assertFalse(wrong_interaction.handled)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "PENDING")

    def test_multiple_pending_requests_make_decision_ambiguous(self):
        first = self.begin()
        with self.assertRaises(RuntimeError):
            next_request = self.make_request()
            self.coordinator.begin(next_request, self.presentation.bind_to(next_request))
        second = self.make_request()
        second = replace(second, interaction_ref=f"interaction-{uuid4().hex}")
        self.provider.create_request(second)
        result = self.respond(first, "yes, proceed")
        self.assertEqual(result.decision, ApprovalDecisionType.AMBIGUOUS)
        self.assertEqual(self.store.get_approval_request(first.request_id).state, "PENDING")
        self.assertEqual(self.store.get_approval_request(second.request_id).state, "PENDING")
        self.coordinator.cancel_all()
        self.provider.cancel(second.request_id, "task_cancelled")

    def test_modified_proposal_supersedes_old_digest_and_gets_new_interaction(self):
        replacement_presentation = replace(
            self.presentation, operation_description="Set the output volume to 20 percent"
        )
        def revise(_old, _presentation, _text):
            new_request = self.make_request()
            return new_request, replacement_presentation.bind_to(new_request)
        coordinator = self.make_coordinator(revise_proposal=revise)
        request = self.make_request()
        request = coordinator.begin(request, self.presentation.bind_to(request))
        result = coordinator.handle_recognition(
            "Set it to 20 percent instead", interaction_ref=request.interaction_ref,
            request_id=request.request_id,
        )
        self.assertEqual(result.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        self.assertIsNotNone(result.replacement_request_id)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "SUPERSEDED")
        new = self.store.get_approval_request(result.replacement_request_id)
        self.assertEqual(new.state, "PENDING")
        self.assertNotEqual(new.request_digest, request.request_digest)
        self.assertNotEqual(new.interaction_ref, request.interaction_ref)
        coordinator.cancel_all()

    def test_no_revision_builder_cancels_old_request_fail_closed(self):
        request = self.begin()
        result = self.respond(request, "Leave the cache files instead")
        self.assertEqual(result.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "CANCELLED")
        self.assertIsNone(self.coordinator.active_request_id)

    def test_expiry_timeout_interruption_and_shutdown_cancel_safely(self):
        request = self.begin()
        self.clock.value += timedelta(minutes=3)
        result = self.respond(request, "yes")
        self.assertEqual(result.decision, ApprovalDecisionType.AMBIGUOUS)
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "EXPIRED")

        request = self.begin()
        self.assertTrue(self.coordinator.timeout(request.request_id))
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "CANCELLED")

        request = self.begin()
        self.assertTrue(self.coordinator.cancel_active("user_interruption"))
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "CANCELLED")

        request = self.begin()
        self.coordinator.cancel_all()
        self.assertEqual(self.store.get_approval_request(request.request_id).state, "CANCELLED")
        with self.assertRaises(RuntimeError):
            next_request = self.make_request()
            self.coordinator.begin(next_request, self.presentation.bind_to(next_request))

    def test_missing_asr_reliability_is_not_invented_and_clear_phrase_is_accepted(self):
        request = self.begin()
        result = self.coordinator.handle_recognition(
            "go ahead", interaction_ref=request.interaction_ref,
            request_id=request.request_id, asr_reliability=None,
        )
        self.assertEqual(result.decision, ApprovalDecisionType.APPROVE)

    def test_outgoing_disclosure_and_required_file_manifest_fail_closed(self):
        with self.assertRaises(ValueError):
            ApprovalPresentation(
                "Search these files", "Cloud provider", "Query is transmitted", True,
                information_leaves_device=True, disclosure_preview="", preview_complete=False,
            )
        with self.assertRaises(ValueError):
            ApprovalPresentation(
                "Clean Downloads", "C:\\Downloads", "Move selected files", True,
                information_leaves_device=False, inspection_complete=False,
                requires_complete_inspection=True,
            )
        item = ApprovalInspectionItem(
            filename="duplicate.txt", full_path="C:\\Downloads\\duplicate.txt",
            size_bytes=12, file_type="text/plain", proposed_operation="move to Recycle Bin",
            reason="Exact content duplicate", reversible=True, destination="Recycle Bin",
            duplicate_group="group-1", content_hash="a" * 64,
            hash_comparison="Matches the retained copy.",
        )
        presentation = ApprovalPresentation(
            "Move one duplicate", "Recycle Bin", "One file moves", True, False,
            inspection_items=(item,), inspection_complete=True, requires_complete_inspection=True,
        )
        self.assertEqual(presentation.inspection_items[0].full_path, item.full_path)


class EngineAndProductionIntegrationTests(unittest.TestCase):
    def test_engine_queues_approval_and_routes_only_context_bound_transcript(self):
        from core.engine import JarvisEngine

        class UI:
            def set_state(self, *_args):
                pass

        engine = JarvisEngine(UI())
        # Use a scoped fake for this Engine routing test; durable behavior is
        # exercised by VoiceApprovalTests above.
        class Provider:
            application_session_id = "session-engine"
            def __init__(self): self.rows = {}
            def create_request(self, request): self.rows[request.request_id] = request; return request
            def get_pending(self, request_id):
                row = self.rows.get(request_id)
                return row if row and row.state == ApprovalState.PENDING else None
            def list_pending(self): return tuple(row for row in self.rows.values() if row.state == ApprovalState.PENDING)
            def record_decision(self, decision):
                row = self.rows[decision.request_id]
                updated = replace(row, state=ApprovalState.APPROVED if decision.decision == ApprovalDecisionType.APPROVE else ApprovalState.DENIED)
                self.rows[decision.request_id] = updated
                return updated
            def cancel(self, request_id, reason="task_cancelled"):
                row = self.rows[request_id]
                self.rows[request_id] = replace(row, state=ApprovalState.CANCELLED)
                return self.rows[request_id]
            def expire(self, now=None): return 0
            def supersede(self, request_id, replacement): return replacement

        provider = Provider()
        spoken = []
        coordinator = VoiceApprovalCoordinator(provider, speak=spoken.append)
        engine.set_voice_approval_coordinator(coordinator)
        now = datetime.now(timezone.utc)
        task_id, execution_id = str(uuid4()), str(uuid4())
        action_id = "engine-test-action"
        digest, target = ApprovalRequest.digest(
            task_id=task_id, step_id="1", execution_id=execution_id,
            action_id=action_id, operation="set_volume_precise",
            classification=ActionClassification.REVERSIBLE, arguments={"level": 30},
            target={"device": "default"}, policy_version="test-v1",
        )
        request = ApprovalRequest(
            str(uuid4()), task_id, "1", execution_id, action_id, "set_volume_precise",
            ActionClassification.REVERSIBLE, digest, target, "test-v1", "session-engine",
            now, now + timedelta(minutes=1),
        )
        presentation = ApprovalPresentation("Set volume to 30 percent", "Default output", "Volume changes", True, False)
        presentation = presentation.bind_to(request)

        # No mic is opened by request submission; this returns a Future that
        # resolves only when the Engine loop consumes the bounded queue.
        with patch("core.engine.sd.InputStream") as input_stream:
            future = engine.begin_voice_approval(request, presentation)
            self.assertEqual(engine._approval_start_queue.qsize(), 1)
            async def start():
                await engine._start_queued_voice_approval(asyncio.get_running_loop(), coordinator)
            asyncio.run(start())
            self.assertTrue(future.done())
            self.assertEqual(future.result().request_id, request.request_id)
            input_stream.assert_not_called()

            active = coordinator.active_request
            consumed = asyncio.run(engine._route_approval_transcript(
                "yes, proceed", active.request_id, active.interaction_ref, _LoopProxy(),
            ))
            self.assertTrue(consumed)
            self.assertEqual(provider.rows[request.request_id].state, ApprovalState.APPROVED)

    def test_stale_engine_transcript_is_consumed_and_never_falls_through(self):
        from core.engine import JarvisEngine
        class UI:
            def set_state(self, *_args): pass
        engine = JarvisEngine(UI())
        class Provider:
            application_session_id = "session-stale"
            def create_request(self, request): self.row = request; return request
            def get_pending(self, request_id): return self.row
            def cancel(self, request_id, reason="task_cancelled"): self.row = replace(self.row, state=ApprovalState.CANCELLED)
        provider = Provider()
        coordinator = VoiceApprovalCoordinator(provider, speak=lambda _text: None)
        engine.set_voice_approval_coordinator(coordinator)
        now = datetime.now(timezone.utc)
        task_id, execution_id, action_id = str(uuid4()), str(uuid4()), "stale-action"
        digest, target = ApprovalRequest.digest(
            task_id=task_id, step_id="1", execution_id=execution_id, action_id=action_id,
            operation="set_volume_precise", classification=ActionClassification.REVERSIBLE,
            arguments={}, target={}, policy_version="p1",
        )
        request = ApprovalRequest(str(uuid4()), task_id, "1", execution_id, action_id,
            "set_volume_precise", ActionClassification.REVERSIBLE, digest, target, "p1",
            provider.application_session_id, now, now + timedelta(minutes=1))
        presentation = ApprovalPresentation("Set volume", "Default", "Change volume", True, False)
        started = coordinator.begin(request, presentation.bind_to(request))
        coordinator.cancel_active("user_interruption")
        class Loop:
            async def run_in_executor(self, *_args, **_kwargs): raise AssertionError("stale speech must not dispatch")
        result = asyncio.run(engine._route_approval_transcript(
            "yes", started.request_id, started.interaction_ref, Loop(),
        ))
        self.assertTrue(result)


class _LoopProxy:
    """A sync executor substitute for the Engine helper's normal call path."""
    async def run_in_executor(self, _executor, function):
        return function()


class ProductionAndQtIntegrationTests(unittest.TestCase):
    def test_production_factory_uses_durable_provider_and_gateway_stays_default_deny(self):
        import main
        from core.approval import DurableApprovalProvider
        from core.action_gateway import DenyConsequentialApprovalProvider, LocalActionExecutionGateway

        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteTaskStore(Path(directory) / "tasks.sqlite3")
            class Engine:
                def __init__(self): self.coordinator = None
                def _speak_text(self, _text): pass
                def set_file_cleanup_proposal_builder(self, builder): self.proposal_builder = builder
                def set_voice_approval_coordinator(self, coordinator): self.coordinator = coordinator
            class UI:
                def show_approval_inspection(self, *_args): return True
            engine = Engine()
            ui = UI()
            with patch("core.task_store.get_default_task_store", return_value=store):
                coordinator = main._configure_voice_approval(engine, ui)
            self.assertIs(engine.coordinator, coordinator)
            self.assertIsNotNone(engine.proposal_builder)
            self.assertIs(coordinator._revise_proposal.__self__, engine.proposal_builder)
            self.assertIsInstance(coordinator._provider, DurableApprovalProvider)
            self.assertEqual(coordinator.application_session_id, coordinator._provider.application_session_id)
            gateway = LocalActionExecutionGateway(store)
            self.assertIsInstance(gateway._approvals, DenyConsequentialApprovalProvider)

    def test_production_engine_flow_records_a_durable_voice_decision(self):
        import main
        from core.engine import JarvisEngine
        case = VoiceApprovalTests(methodName="test_announcement_and_exact_spoken_approval_are_durable")
        case.setUp()
        try:
            class UI:
                def set_state(self, *_args): pass
                def show_approval_inspection(self, *_args): return True
            ui = UI()
            engine = JarvisEngine(ui)
            engine._speak_text = case.spoken.append
            with patch("core.task_store.get_default_task_store", return_value=case.store):
                coordinator = main._configure_voice_approval(engine, ui)
            request = replace(case.make_request(), application_session_id=coordinator.application_session_id)
            presentation = case.presentation.bind_to(request)
            future = engine.begin_voice_approval(request, presentation)
            async def start():
                await engine._start_queued_voice_approval(asyncio.get_running_loop(), coordinator)
            asyncio.run(start())
            active = coordinator.active_request
            self.assertEqual(future.result().request_id, active.request_id)
            asyncio.run(engine._route_approval_transcript(
                "yes, proceed", active.request_id, active.interaction_ref, _LoopProxy(),
            ))
            self.assertEqual(case.store.get_approval_request(request.request_id).state, "APPROVED")
            self.assertIn("Set the output volume to 30 percent", case.spoken[0])
        finally:
            case.tearDown()

    def test_application_cleanup_cancels_active_voice_approval(self):
        import main
        case = VoiceApprovalTests(methodName="test_announcement_and_exact_spoken_approval_are_durable")
        case.setUp()
        try:
            request = case.begin()
            class Engine:
                def stop_voice_approvals(self): case.coordinator.cancel_all("application_shutdown")
            class UI:
                _jarvis_engine = Engine()
            ui = UI()
            main._stop_runtime(ui)
            self.assertEqual(case.store.get_approval_request(request.request_id).state, "CANCELLED")
            self.assertTrue(ui._runtime_shutdown_complete)
        finally:
            case.tearDown()

    @unittest.skipUnless(os.environ.get("MK37_RUN_QT_APPROVAL_TESTS", "1") == "1", "Qt offscreen test disabled")
    def test_qt_inspection_is_queued_modeless_paginated_and_display_only(self):
        try:
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication, QPushButton
            from ui.dynamic_island import DynamicIslandQt
        except ImportError as exc:
            self.skipTest(f"PyQt6 unavailable: {exc}")

        app = QApplication.instance() or QApplication([])
        widget = DynamicIslandQt()
        now = datetime.now(timezone.utc)
        task_id, execution_id = str(uuid4()), str(uuid4())
        action_id = "qt-inspection"
        digest, target = ApprovalRequest.digest(
            task_id=task_id, step_id="1", execution_id=execution_id,
            action_id=action_id, operation="file_create",
            classification=ActionClassification.REVERSIBLE, arguments={}, target={}, policy_version="qt-v1",
        )
        request = ApprovalRequest(str(uuid4()), task_id, "1", execution_id, action_id, "file_create",
            ActionClassification.REVERSIBLE, digest, target, "qt-v1", "session-qt", now,
            now + timedelta(minutes=1))
        items = tuple(ApprovalInspectionItem(
            filename=f"file-{index}.txt", full_path=f"C:\\Downloads\\file-{index}.txt",
            size_bytes=index, file_type="text/plain", proposed_operation="move to Recycle Bin",
            reason="duplicate", reversible=True, destination="Recycle Bin",
            file_identity=f"test-id-{index}", verified=True,
        ) for index in range(55))
        presentation = ApprovalPresentation(
            "Move 55 duplicate files", "Recycle Bin", "Files will move", True, False,
            inspection_items=items, inspection_complete=True, requires_complete_inspection=True,
        )
        timer_fired = []
        QTimer.singleShot(0, lambda: timer_fired.append(True))
        class Provider:
            application_session_id = "session-qt"
            def create_request(self, item): self.row = item; return item
            def get_pending(self, _request_id): return self.row
            def record_decision(self, _decision): raise AssertionError("inspection must not decide")
            def cancel(self, _request_id, reason="task_cancelled"): self.row = replace(self.row, state=ApprovalState.CANCELLED)
            def expire(self, _now=None): return 0
            def supersede(self, _request_id, replacement): return replacement
        provider = Provider()
        coordinator = VoiceApprovalCoordinator(
            provider, speak=lambda _text: None, show_details=widget.show_approval_inspection,
        )
        request = coordinator.begin(request, presentation.bind_to(request))
        result = []
        worker = threading.Thread(target=lambda: result.append(coordinator.handle_recognition(
            "show me", interaction_ref=request.interaction_ref, request_id=request.request_id,
        )))
        worker.start()
        worker.join(timeout=1)
        from PyQt6.QtCore import QEventLoop
        deadline = time.monotonic() + 3
        loop = QEventLoop()
        poll = QTimer()
        poll.setInterval(10)
        def finish_when_ready():
            if widget._approval_inspection_dialog is not None or time.monotonic() >= deadline:
                poll.stop()
                loop.quit()
        poll.timeout.connect(finish_when_ready)
        poll.start()
        QTimer.singleShot(0, finish_when_ready)
        loop.exec()
        poll.deleteLater()
        app.processEvents()
        dialog = widget._approval_inspection_dialog
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].decision, ApprovalDecisionType.REQUEST_DETAILS)
        self.assertIsNotNone(dialog)
        self.assertTrue(timer_fired)
        self.assertFalse(dialog.isModal())
        self.assertEqual(dialog.thread(), app.thread())
        self.assertIn("Page 1 of 2", widget._approval_inspection_page_label.text())
        self.assertIn("file-0.txt", widget._approval_inspection_text.toPlainText())
        self.assertIn("File identity: test-id-0", widget._approval_inspection_text.toPlainText())
        buttons = [b.text().lower() for b in dialog.findChildren(QPushButton)]
        self.assertTrue(all("approve" not in label and "deny" not in label and "confirm" not in label for label in buttons))
        widget._approval_inspection_next.click()
        self.assertIn("Page 2 of 2", widget._approval_inspection_page_label.text())
        self.assertIn("file-54.txt", widget._approval_inspection_text.toPlainText())
        dialog.close()
        app.processEvents()
        self.assertEqual(buttons, ["previous page", "next page"])
        self.assertEqual(provider.row.state, ApprovalState.PENDING)
        self.assertIsNotNone(coordinator.active_request_id)
        coordinator.cancel_all()
        widget._timer.stop()
        widget._notif_timer.stop()
        widget._hover_collapse_timer.stop()
        widget.close()


if __name__ == "__main__":
    unittest.main()
