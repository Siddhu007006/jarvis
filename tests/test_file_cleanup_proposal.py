from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _path_key(path):
    return str(path).casefold()

from core.action_gateway import (
    ActionExecutionContext, ActionRejected, LocalActionExecutionGateway,
)
from core.approval import ApprovalDecisionType, ApprovalState, DurableApprovalProvider
from core.file_cleanup import (
    RECYCLE_BIN_OPERATION, CleanupSelection, FileCleanupInspector,
    FileCleanupProposalBuilder, FileRoot, parse_cleanup_request,
)
from core.task_store import SQLiteTaskStore
from core.voice_approval import VoiceApprovalCoordinator


class FileCleanupInspectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.downloads = self.base / "Downloads"
        self.chrome = self.base / "ChromeCache"
        self.edge = self.base / "EdgeCache"
        self.downloads.mkdir()
        self.chrome.mkdir()
        self.edge.mkdir()
        (self.downloads / "a.bin").write_bytes(b"same-content")
        (self.downloads / "b.bin").write_bytes(b"same-content")
        (self.downloads / "different.bin").write_bytes(b"other-content")
        (self.chrome / "cache.dat").write_bytes(b"private-browser-cache")
        self.outside = self.base / "unmapped-temporary-looking-file.tmp"
        self.outside.write_bytes(b"not-inspected")
        self.roots = (
            FileRoot("downloads", "Downloads", self.downloads),
            FileRoot("chrome_cache", "Chrome cache", self.chrome),
            FileRoot("edge_cache", "Edge cache", self.edge),
        )
        self.inspector = FileCleanupInspector(self.roots)

    def tearDown(self):
        self.temp.cleanup()

    def test_content_duplicates_and_explicit_cache_classification(self):
        before = self._tree_digest()
        scan = self.inspector.inspect(CleanupSelection())
        after = self._tree_digest()
        paths = {Path(item.path).name: item for item in scan.candidates}
        self.assertEqual(set(paths), {"b.bin", "cache.dat"})
        self.assertEqual(paths["b.bin"].sha256, hashlib.sha256(b"same-content").hexdigest())
        self.assertIsNotNone(paths["b.bin"].duplicate_group)
        self.assertIn("SHA-256", paths["b.bin"].reason)
        self.assertEqual(paths["cache.dat"].root_key, "chrome_cache")
        self.assertIsNone(paths["cache.dat"].sha256)
        self.assertNotIn(str(self.outside), {item.path for item in scan.candidates})
        self.assertEqual(before, after, "inspection must not mutate any source file")

    def test_duplicate_only_scope_excludes_cache_files(self):
        scan = self.inspector.inspect(CleanupSelection(include_duplicates=True, include_cache=False))
        self.assertEqual([Path(item.path).name for item in scan.candidates], ["b.bin"])

    def test_symbolic_links_are_excluded_without_following_targets(self):
        link = self.downloads / "linked-copy.bin"
        try:
            link.symlink_to(self.downloads / "a.bin")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symbolic links unavailable in this environment: {exc}")
        with patch.object(self.inspector, "_hash_stable_file", wraps=self.inspector._hash_stable_file) as hasher:
            scan = self.inspector.inspect(CleanupSelection(roots=("downloads",), include_duplicates=True, include_cache=False))
        self.assertEqual(hasher.call_count, 2, "the symbolic link must not be followed into the duplicate bucket")
        self.assertEqual([Path(item.path).name for item in scan.candidates], ["b.bin"])

    def test_single_same_size_file_is_not_hashed_and_not_called_duplicate(self):
        single_root = self.base / "single-only"
        single_root.mkdir()
        single = single_root / "single.dat"
        single.write_bytes(b"one")
        inspector = FileCleanupInspector((FileRoot("downloads", "Downloads", single_root),))
        with patch.object(inspector, "_hash_stable_file", side_effect=AssertionError("singletons are not hashed")):
            scan = inspector.inspect(CleanupSelection(roots=("downloads",), include_duplicates=True, include_cache=False))
        self.assertFalse(scan.candidates)

    def test_changed_or_unreadable_file_is_not_called_duplicate(self):
        inspector = FileCleanupInspector((self.roots[0],))
        with patch.object(inspector, "_hash_stable_file", return_value=None):
            scan = inspector.inspect(CleanupSelection(roots=("downloads",), include_duplicates=True, include_cache=False))
        self.assertFalse(scan.candidates)
        self.assertFalse(scan.complete)
        self.assertTrue(any("changed or became unreadable" in item for item in scan.inaccessible))

    def test_cache_file_change_is_excluded_from_manifest(self):
        with patch.object(self.inspector, "_file_unchanged", return_value=False):
            scan = self.inspector.inspect(CleanupSelection())
        self.assertFalse(scan.complete)
        self.assertNotIn("cache.dat", {Path(item.path).name for item in scan.candidates})
        self.assertTrue(any("cache file changed" in item for item in scan.inaccessible))

    def test_inaccessible_entry_and_unavailable_roots_are_reported(self):
        real_scandir = os.scandir

        def controlled_scandir(path):
            if Path(path) == self.chrome:
                raise PermissionError("test only")
            return real_scandir(path)

        with patch("core.file_cleanup.os.scandir", side_effect=controlled_scandir):
            scan = self.inspector.inspect(CleanupSelection())
        self.assertFalse(scan.complete)
        self.assertTrue(any("Chrome cache" in entry for entry in scan.inaccessible))

        only_downloads = FileCleanupInspector((self.roots[0],))
        scan = only_downloads.inspect(CleanupSelection())
        self.assertTrue(any("Chrome" in entry for entry in scan.unavailable_roots))
        self.assertTrue(any("Edge" in entry for entry in scan.unavailable_roots))

    def test_entry_limit_marks_partial_coverage(self):
        inspector = FileCleanupInspector(self.roots, max_entries=1)
        scan = inspector.inspect(CleanupSelection())
        self.assertFalse(scan.complete)
        self.assertTrue(any("safety limit" in warning for warning in scan.warnings))

    def test_hash_byte_limits_fail_closed_without_unverified_duplicate_candidates(self):
        inspector = FileCleanupInspector(
            (self.roots[0],), max_hash_file_bytes=1, max_hash_bytes=1,
        )
        scan = inspector.inspect(CleanupSelection(roots=("downloads",), include_duplicates=True, include_cache=False))
        self.assertFalse(scan.candidates)
        self.assertFalse(scan.complete)
        self.assertTrue(any("hashing safety limit" in warning for warning in scan.warnings))

    def test_supported_intent_never_accepts_arbitrary_model_or_user_paths(self):
        query = parse_cleanup_request("Find duplicate files in Downloads")
        self.assertTrue(query.matched)
        self.assertEqual(query.selection.roots, ("downloads",))
        self.assertFalse(query.selection.include_cache)
        cache_query = parse_cleanup_request("Identify cache files")
        self.assertEqual(cache_query.selection.roots, ("chrome_cache", "edge_cache"))
        self.assertFalse(cache_query.selection.include_duplicates)
        rejected = parse_cleanup_request(r"Clean up C:\Users\me\Desktop")
        self.assertTrue(rejected.matched)
        self.assertIsNotNone(rejected.refusal)
        self.assertFalse(parse_cleanup_request("tell me a joke").matched)

    def _tree_digest(self):
        digest = hashlib.sha256()
        for path in sorted(self.base.rglob("*")):
            if path.is_file() and not path.is_symlink():
                digest.update(str(path.relative_to(self.base)).encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()


class FileCleanupProposalFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.downloads = self.base / "Downloads"
        self.chrome = self.base / "ChromeCache"
        self.downloads.mkdir()
        self.chrome.mkdir()
        self.retained = self.downloads / "a-retained.txt"
        self.duplicate = self.downloads / "b-duplicate.txt"
        self.retained.write_text("identical bytes", encoding="utf-8")
        self.duplicate.write_text("identical bytes", encoding="utf-8")
        (self.chrome / "cache-item.bin").write_bytes(b"cache-by-location")
        self.before = self._tree_digest()
        self.store = SQLiteTaskStore(self.base / "tasks.sqlite3")
        self.session = f"session-{uuid4().hex}"
        self.provider = DurableApprovalProvider(self.store, self.session)
        inspector = FileCleanupInspector((
            FileRoot("downloads", "Downloads", self.downloads),
            FileRoot("chrome_cache", "Chrome cache", self.chrome),
        ))
        self.builder = FileCleanupProposalBuilder(self.store, self.session, inspector=inspector)
        self.spoken: list[str] = []
        self.shown = []
        self.coordinator = VoiceApprovalCoordinator(
            self.provider, speak=self.spoken.append,
            show_details=lambda request, presentation: self.shown.append((request, presentation)) or True,
            revise_proposal=self.builder.revise, on_terminal=self.builder.on_terminal,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_engine_production_entry_point_creates_trusted_proposal_before_router(self):
        from core.engine import JarvisEngine

        class UI:
            def set_state(self, *_args):
                raise AssertionError("cleanup intent must not fall through to the LLM path")

        engine = JarvisEngine(UI())
        engine.set_file_cleanup_proposal_builder(self.builder)
        engine.set_voice_approval_coordinator(self.coordinator)
        with patch("core.engine._get_router", side_effect=AssertionError("router should not run")):
            response = engine._think("Find duplicate files in Downloads")
        self.assertIn("read-only review", response)
        self.assertEqual(engine._approval_start_queue.qsize(), 1)
        request, presentation, _future = engine._approval_start_queue.get_nowait()
        self.assertEqual(request.operation, RECYCLE_BIN_OPERATION)
        self.assertEqual(len(presentation.inspection_items), 1)
        self.assertEqual(_path_key(presentation.inspection_items[0].full_path), _path_key(self.duplicate))
        self.assertEqual(presentation.inspection_items[0].proposed_operation, "Move to Recycle Bin (not executed in this phase)")
        self.builder.on_start_failed(request)
        self.assertEqual(self.store.get_task(request.task_id).lifecycle_state.value, "NEEDS_USER")

    def test_end_to_end_engine_coordinator_qt_and_durable_approval_path(self):
        try:
            from PyQt6.QtWidgets import QApplication
            from ui.dynamic_island import DynamicIslandQt
        except ImportError as exc:
            self.skipTest(f"PyQt6 unavailable: {exc}")
        from core.engine import JarvisEngine

        app = QApplication.instance() or QApplication([])
        widget = DynamicIslandQt()
        coordinator = VoiceApprovalCoordinator(
            self.provider, speak=self.spoken.append,
            show_details=widget.show_approval_inspection,
            revise_proposal=self.builder.revise, on_terminal=self.builder.on_terminal,
        )

        class UI:
            def set_state(self, *_args): pass

        engine = JarvisEngine(UI())
        engine._speak_text = self.spoken.append  # TTS output capture; no audio device is opened.
        engine.set_file_cleanup_proposal_builder(self.builder)
        engine.set_voice_approval_coordinator(coordinator)
        before = self._tree_digest()
        try:
            with patch("core.engine._get_router", side_effect=AssertionError("intent must be consumed before router")):
                response = engine._think("Identify cache and duplicate files")
            self.assertIn("read-only review", response)
            future = engine._approval_start_queue.queue[0][2]

            async def start_and_show():
                await engine._start_queued_voice_approval(asyncio.get_running_loop(), coordinator)
                active = coordinator.active_request
                await engine._route_approval_transcript(
                    "Show me", active.request_id, active.interaction_ref, asyncio.get_running_loop(),
                )
                return active

            active = asyncio.run(start_and_show())
            self.assertTrue(future.done())
            self.assertEqual(self.provider.get_pending(active.request_id).state, ApprovalState.PENDING)
            app.processEvents()
            body = widget._approval_inspection_text.toPlainText()
            self.assertIn(_path_key(self.duplicate), body.casefold())
            self.assertIn("File identity:", body)
            self.assertIn(active.request_digest, body)

            async def revise():
                await engine._route_approval_transcript(
                    "Show only the duplicate files", active.request_id,
                    active.interaction_ref, asyncio.get_running_loop(),
                )

            asyncio.run(revise())
            revised = coordinator.active_request
            self.assertEqual(self.store.get_approval_request(active.request_id).state, "SUPERSEDED")
            app.processEvents()
            revised_body = widget._approval_inspection_text.toPlainText()
            self.assertIn(revised.request_digest, revised_body)
            self.assertIn(_path_key(self.duplicate), revised_body.casefold())
            self.assertNotIn("cache-item.bin", revised_body)
            self.assertTrue(any("review 1 exact file candidate" in line for line in self.spoken))

            async def approve():
                await engine._route_approval_transcript(
                    "Proceed", revised.request_id, revised.interaction_ref, asyncio.get_running_loop(),
                )

            asyncio.run(approve())
            self.assertEqual(self.store.get_approval_request(revised.request_id).state, "APPROVED")
            self.assertEqual(self.store.get_task(revised.task_id).lifecycle_state.value, "NEEDS_USER")
            self.assertNotIn(_path_key(self.duplicate), repr(self.store.get_approval_request(revised.request_id)).casefold())
            self.assertNotIn(_path_key(self.duplicate), repr(self.store.get_task(revised.task_id).to_dict()).casefold())
            self.assertTrue(any("not been executed" in line.lower() for line in self.spoken))
            self.assertEqual(before, self._tree_digest())

            async def normal_turn_is_not_claimed_by_approval():
                return await engine._route_approval_transcript(
                    "continue our normal conversation", None, None, asyncio.get_running_loop(),
                )

            self.assertFalse(asyncio.run(normal_turn_is_not_claimed_by_approval()))
        finally:
            engine.stop_voice_approvals()
            if widget._approval_inspection_dialog is not None:
                widget._approval_inspection_dialog.close()
            for timer_name in ("_timer", "_notif_timer", "_hover_collapse_timer"):
                timer = getattr(widget, timer_name, None)
                if timer is not None:
                    timer.stop()
            widget.close()
            app.processEvents()

    def test_voice_details_revision_digest_and_explicit_approval_are_durable_without_dispatch(self):
        proposal = self.builder.create_for_utterance("Identify cache and duplicate files")
        before_request_digest = proposal.request.request_digest
        original_paths = {item.full_path.casefold() for item in proposal.presentation.inspection_items}
        active = self.coordinator.begin(proposal.request, proposal.presentation)

        shown = self.coordinator.handle_recognition(
            "Show me.", request_id=active.request_id, interaction_ref=active.interaction_ref,
        )
        self.assertEqual(shown.decision, ApprovalDecisionType.REQUEST_DETAILS)
        self.assertEqual(self.provider.get_pending(active.request_id).state, ApprovalState.PENDING)
        self.assertEqual(self.shown[0][1].inspection_items, proposal.presentation.inspection_items)

        revised = self.coordinator.handle_recognition(
            "Show only the duplicate files", request_id=active.request_id,
            interaction_ref=active.interaction_ref,
        )
        self.assertEqual(revised.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        self.assertIsNotNone(revised.replacement_request_id)
        current = self.coordinator.active_request
        self.assertEqual(self.store.get_approval_request(active.request_id).state, "SUPERSEDED")
        self.assertNotEqual(current.request_digest, before_request_digest)
        self.assertNotEqual(current.target_digest, proposal.request.target_digest)
        self.assertEqual(
            {item.path.casefold() for item in self.builder._proposals[current.request_id].manifest},
            {_path_key(self.duplicate)},
        )
        self.assertGreater(len(original_paths), len(self.builder._proposals[current.request_id].manifest))

        accepted = self.coordinator.handle_recognition(
            "Proceed.", request_id=current.request_id, interaction_ref=current.interaction_ref,
        )
        self.assertEqual(accepted.decision, ApprovalDecisionType.APPROVE)
        self.assertEqual(self.store.get_approval_request(current.request_id).state, "APPROVED")
        task = self.store.get_task(current.task_id)
        self.assertEqual(task.lifecycle_state.value, "NEEDS_USER")
        attempt = self.store.list_execution_attempts(current.task_id)[0]
        self.assertEqual(attempt.status.value, "UNKNOWN")
        self.assertIn("not been executed", self.spoken[-1].lower())
        self.assertEqual(self.before, self._tree_digest())

    def test_supported_revisions_and_unsupported_revision_preserves_pending_request(self):
        proposal = self.builder.create_for_utterance("Clean up cache and duplicate files")
        active = self.coordinator.begin(proposal.request, proposal.presentation)
        result = self.coordinator.handle_recognition(
            "Only inspect Downloads", request_id=active.request_id,
            interaction_ref=active.interaction_ref,
        )
        self.assertEqual(result.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        current = self.coordinator.active_request
        self.assertEqual(self.builder._proposals[current.request_id].selection.roots, ("downloads",))
        self.assertTrue(self.builder._proposals[current.request_id].selection.include_cache)
        self.assertEqual(self.builder._proposals[current.request_id].manifest[0].root_key, "downloads")

        clarification = self.coordinator.handle_recognition(
            "Only inspect my desktop", request_id=current.request_id,
            interaction_ref=current.interaction_ref,
        )
        self.assertEqual(clarification.decision, ApprovalDecisionType.AMBIGUOUS)
        self.assertEqual(self.provider.get_pending(current.request_id).state, ApprovalState.PENDING)
        self.assertEqual(self.coordinator.active_request_id, current.request_id)
        self.assertIn("Which do you want", self.spoken[-1])

        result = self.coordinator.handle_recognition(
            "Leave the cache files", request_id=current.request_id,
            interaction_ref=current.interaction_ref,
        )
        self.assertEqual(result.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        revised = self.coordinator.active_request
        self.assertEqual(self.store.get_approval_request(current.request_id).state, "SUPERSEDED")
        self.assertFalse(self.builder._proposals[revised.request_id].selection.include_cache)

    def test_denial_phrase_and_ambiguous_response(self):
        proposal = self.builder.create_for_utterance("Find duplicate files")
        active = self.coordinator.begin(proposal.request, proposal.presentation)
        ambiguous = self.coordinator.handle_recognition(
            "maybe later", request_id=active.request_id, interaction_ref=active.interaction_ref,
        )
        self.assertEqual(ambiguous.decision, ApprovalDecisionType.AMBIGUOUS)
        self.assertEqual(self.provider.get_pending(active.request_id).state, ApprovalState.PENDING)
        denied = self.coordinator.handle_recognition(
            "Don't do anything", request_id=active.request_id, interaction_ref=active.interaction_ref,
        )
        self.assertEqual(denied.decision, ApprovalDecisionType.DENY)
        self.assertEqual(self.store.get_approval_request(active.request_id).state, "DENIED")
        self.assertEqual(self.store.get_task(active.task_id).lifecycle_state.value, "NEEDS_USER")
        self.assertEqual(self.before, self._tree_digest())

    def test_stale_response_does_not_approve_current_request(self):
        proposal = self.builder.create_for_utterance("Find duplicate files")
        active = self.coordinator.begin(proposal.request, proposal.presentation)
        self.coordinator.handle_recognition(
            "Move duplicates to Recycle Bin", request_id=active.request_id,
            interaction_ref=active.interaction_ref,
        )
        current = self.coordinator.active_request
        stale = self.coordinator.handle_recognition(
            "Proceed", request_id=active.request_id, interaction_ref=active.interaction_ref,
        )
        self.assertFalse(stale.handled)
        self.assertEqual(self.provider.get_pending(current.request_id).state, ApprovalState.PENDING)

    def test_move_duplicates_to_recycle_bin_revision_contains_only_verified_duplicates(self):
        proposal = self.builder.create_for_utterance("Clean up cache and duplicate files")
        active = self.coordinator.begin(proposal.request, proposal.presentation)
        result = self.coordinator.handle_recognition(
            "Move the duplicates to Recycle Bin", request_id=active.request_id,
            interaction_ref=active.interaction_ref,
        )
        self.assertEqual(result.decision, ApprovalDecisionType.MODIFY_PROPOSAL)
        revised = self.coordinator.active_request
        manifest = self.builder._proposals[revised.request_id].manifest
        self.assertEqual([item.path.casefold() for item in manifest], [_path_key(self.duplicate)])
        self.assertEqual(revised.operation, RECYCLE_BIN_OPERATION)

    def test_qt_panel_displays_exact_proposal_manifest_and_file_identity(self):
        try:
            from PyQt6.QtWidgets import QApplication
            from ui.dynamic_island import DynamicIslandQt
        except ImportError as exc:
            self.skipTest(f"PyQt6 unavailable: {exc}")
        app = QApplication.instance() or QApplication([])
        proposal = self.builder.create_for_utterance("Identify cache and duplicate files")
        widget = DynamicIslandQt()
        try:
            self.assertTrue(widget.show_approval_inspection(proposal.request, proposal.presentation))
            app.processEvents()
            body = widget._approval_inspection_text.toPlainText()
            self.assertIn(_path_key(self.duplicate), body.casefold())
            self.assertIn(proposal.presentation.inspection_items[0].file_identity, body)
            self.assertIn(proposal.request.request_digest, body)
            self.assertIn("Move to Recycle Bin (not executed in this phase)", body)
            self.assertEqual(
                {item.full_path for item in proposal.presentation.inspection_items},
                {row.full_path for row in self.builder._proposals[proposal.request.request_id].presentation.inspection_items},
            )
        finally:
            if widget._approval_inspection_dialog is not None:
                widget._approval_inspection_dialog.close()
            for timer_name in ("_timer", "_notif_timer", "_hover_collapse_timer"):
                timer = getattr(widget, timer_name, None)
                if timer is not None:
                    timer.stop()
            widget.close()
            app.processEvents()
            self.builder.on_start_failed(proposal.request)

    def test_a_second_durable_request_is_not_allowed_to_make_voice_scope_ambiguous(self):
        first = self.builder.create_for_utterance("Find duplicate files")
        active = self.coordinator.begin(first.request, first.presentation)
        second = self.builder.create_for_utterance("Find duplicate files")
        with self.assertRaisesRegex(RuntimeError, "another durable approval"):
            self.coordinator.begin(second.request, second.presentation)
        self.builder.on_start_failed(second.request)
        self.assertEqual(self.coordinator.active_request_id, active.request_id)

    def test_gateway_still_denies_unregistered_cleanup_operation(self):
        proposal = self.builder.create_for_utterance("Find duplicate files")
        entry = self.builder._tasks[proposal.request.task_id]
        adapter = entry[0]
        task = adapter.task
        context = ActionExecutionContext(
            task_id=task.task_id, execution_id=proposal.request.execution_id,
            step_id="1", owner_id=task.owner_id, fencing_token=task.fencing_token,
            expected_version=task.version, authorization_ref=task.authorization_ref,
        )
        called = []
        gateway = LocalActionExecutionGateway(self.store)
        with self.assertRaises(ActionRejected):
            gateway.execute(adapter, context, RECYCLE_BIN_OPERATION, {}, lambda: called.append(True))
        self.assertFalse(called)
        self.builder.on_start_failed(proposal.request)

    def _tree_digest(self):
        digest = hashlib.sha256()
        for root in (self.downloads, self.chrome):
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.is_symlink():
                    digest.update(str(path.relative_to(self.base)).encode())
                    digest.update(path.read_bytes())
        return digest.hexdigest()


if __name__ == "__main__":
    unittest.main()
