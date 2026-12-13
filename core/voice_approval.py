"""Voice-first conversational approval coordination.

This layer accepts already-recorded ASR text from JarvisEngine. It owns no
microphone, does not call an LLM to authorize actions, and never executes tools.
"""
from __future__ import annotations

import re
import threading
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from core.approval import (
    ApprovalDecision, ApprovalDecisionType, ApprovalProvider, ApprovalRequest,
    ApprovalState,
)
from core.task_contract import ActionClassification

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApprovalInspectionItem:
    """Trusted, read-only row for an exact file-operation manifest."""
    filename: str
    full_path: str
    size_bytes: int
    file_type: str
    proposed_operation: str
    reason: str
    reversible: bool
    destination: str
    duplicate_group: str | None = None
    content_hash: str | None = None
    hash_comparison: str | None = None
    file_identity: str | None = None
    verified: bool = False

    def __post_init__(self):
        for name in ("filename", "full_path", "file_type", "proposed_operation", "reason", "destination"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > 2048:
                raise ValueError(f"invalid inspection item field: {name}")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int) or self.size_bytes < 0:
            raise ValueError("size_bytes must be a non-negative integer")
        if not isinstance(self.reversible, bool):
            raise ValueError("reversible must be a boolean")
        if not isinstance(self.verified, bool):
            raise ValueError("verified must be a boolean")
        if self.content_hash is not None and not re.fullmatch(r"[0-9a-f]{64}", self.content_hash):
            raise ValueError("content_hash must be a lowercase SHA-256 digest")
        for name in ("duplicate_group", "hash_comparison", "file_identity"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or len(value) > 2048):
                raise ValueError(f"invalid inspection item field: {name}")


class ProposalClarificationRequired(ValueError):
    """A proposal revision cannot be represented safely without clarification."""


@dataclass(frozen=True)
class ApprovalPresentation:
    """Trusted transient description; this content is not persisted in TaskStore."""
    operation_description: str
    target_description: str
    impact_summary: str
    reversible: bool
    information_leaves_device: bool
    disclosure_preview: str = ""
    preview_complete: bool = True
    detail_text: str = ""
    inspection_items: tuple[ApprovalInspectionItem, ...] = ()
    inspection_complete: bool = True
    coverage_complete: bool = True
    requires_complete_inspection: bool = False
    exact_approval_phrases: tuple[str, ...] = ()
    bound_request_id: str | None = None
    bound_request_digest: str | None = None
    bound_target_digest: str | None = None

    def __post_init__(self):
        for name in ("operation_description", "target_description", "impact_summary"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > 2000:
                raise ValueError(f"invalid trusted presentation field: {name}")
        if not isinstance(self.reversible, bool) or not isinstance(self.information_leaves_device, bool):
            raise ValueError("presentation risk flags must be booleans")
        if (not isinstance(self.preview_complete, bool) or not isinstance(self.inspection_complete, bool)
                or not isinstance(self.coverage_complete, bool)):
            raise ValueError("presentation completeness flags must be booleans")
        if not isinstance(self.disclosure_preview, str) or len(self.disclosure_preview) > 6000:
            raise ValueError("disclosure_preview is invalid or too long")
        if self.information_leaves_device and (not self.preview_complete or not self.disclosure_preview.strip()):
            raise ValueError("outgoing data requires a complete, explicit preview")
        if self.requires_complete_inspection and (not self.inspection_complete or not self.inspection_items):
            raise ValueError("this operation requires a complete exact inspection manifest")
        if not isinstance(self.detail_text, str) or len(self.detail_text) > 100_000:
            raise ValueError("detail_text is invalid or too long")
        if not isinstance(self.inspection_items, tuple) or any(
            not isinstance(item, ApprovalInspectionItem) for item in self.inspection_items
        ):
            raise ValueError("inspection_items must be a tuple of trusted inspection rows")
        if not isinstance(self.exact_approval_phrases, tuple) or any(
            not isinstance(phrase, str) or not phrase.strip() or len(phrase) > 300
            for phrase in self.exact_approval_phrases
        ):
            raise ValueError("exact_approval_phrases must contain bounded strings")
        binding = (self.bound_request_id, self.bound_request_digest, self.bound_target_digest)
        if any(value is not None for value in binding):
            if any(not isinstance(value, str) or not value for value in binding):
                raise ValueError("presentation binding must include request ID and both digests")
            if any(not re.fullmatch(r"[0-9a-f]{64}", digest) for digest in binding[1:]):
                raise ValueError("presentation binding digests must be lowercase SHA-256")

    def bind_to(self, request: ApprovalRequest) -> "ApprovalPresentation":
        """Return this trusted description explicitly scoped to one immutable request."""
        return replace(
            self,
            bound_request_id=request.request_id,
            bound_request_digest=request.request_digest,
            bound_target_digest=request.target_digest,
        )

    def is_bound_to(self, request: ApprovalRequest) -> bool:
        return (
            self.bound_request_id == request.request_id
            and self.bound_request_digest == request.request_digest
            and self.bound_target_digest == request.target_digest
        )


@dataclass(frozen=True)
class ApprovalInteractionResult:
    handled: bool
    decision: ApprovalDecisionType | None
    response_text: str
    request_id: str | None = None
    interaction_ref: str | None = None
    replacement_request_id: str | None = None


class VoiceApprovalCoordinator:
    """Serial approval conversation bound to durable request and interaction IDs."""

    _APPROVE = {
        "yes proceed", "proceed", "go ahead", "do it", "approve this",
        "approve", "yes approve", "yes please proceed",
    }
    _DENY = {
        "no", "no dont do it", "do not do it", "dont do it", "cancel",
        "leave everything as it is", "leave everything as is", "deny this", "deny",
        "dont do anything", "don t do anything", "do not do anything", "do nothing",
    }
    _DETAILS = {
        "show me", "show me the files", "show the files", "what exactly are you changing",
        "tell me more", "what will you do", "give me more details", "inspect this",
    }
    _YES = {"yes", "yeah", "yep", "sure"}
    _NO = {"nope"}
    _MODIFICATION_MARKERS = (
        "instead", "only", "leave", "rather", "except", "keep", "change",
        "make it", "move them", "move the", "do not delete", "dont delete",
        "not permanently", "recycle bin",
    )

    def __init__(
        self,
        provider: ApprovalProvider,
        *,
        speak: Callable[[str], None],
        show_details: Callable[[ApprovalRequest, ApprovalPresentation], bool] | None = None,
        revise_proposal: Callable[[ApprovalRequest, ApprovalPresentation, str], tuple[ApprovalRequest, ApprovalPresentation] | None] | None = None,
        on_terminal: Callable[[ApprovalRequest], None] | None = None,
        clarify: Callable[[str], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        require_exact_phrase: bool = False,
    ):
        self._provider = provider
        self._speak = speak
        self._show_details = show_details
        self._revise_proposal = revise_proposal
        self._on_terminal = on_terminal
        self._clarify = clarify
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._require_exact_phrase = require_exact_phrase
        self._lock = threading.RLock()
        self._pending: dict[str, tuple[ApprovalRequest, ApprovalPresentation]] = {}
        self._order: list[str] = []
        self._active_id: str | None = None
        self._closed = False

    @property
    def application_session_id(self) -> str:
        return self._provider.application_session_id

    @property
    def active_interaction_ref(self) -> str | None:
        active = self.active_request
        return active.interaction_ref if active else None

    @property
    def active_request_id(self) -> str | None:
        active = self.active_request
        return active.request_id if active else None

    @property
    def active_request(self) -> ApprovalRequest | None:
        with self._lock:
            item = self._pending.get(self._active_id) if self._active_id else None
            return item[0] if item else None

    @property
    def pending_request_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._order)

    def begin(self, request: ApprovalRequest, presentation: ApprovalPresentation) -> ApprovalRequest:
        """Persist and queue an exact request, announcing only the active one."""
        if not isinstance(presentation, ApprovalPresentation):
            raise TypeError("presentation must be trusted ApprovalPresentation data")
        if not presentation.is_bound_to(request):
            raise ValueError("presentation does not match the exact request and target digests")
        with self._lock:
            if self._closed:
                raise RuntimeError("approval coordinator is closed")
            if request.state != ApprovalState.PENDING:
                raise ValueError("only pending requests can start an interaction")
            if request.classification == ActionClassification.UNKNOWN:
                raise PermissionError("UNKNOWN actions are not eligible for voice approval")
            if request.expires_at <= self._clock():
                raise ValueError("approval request is already expired")
            if request.application_session_id != self.application_session_id:
                raise ValueError("approval request belongs to another application session")
            if request.request_id in self._pending:
                raise ValueError("approval request is already active")
            if len(self._order) >= 4:
                raise RuntimeError("approval interaction queue is full")
            if hasattr(self._provider, "list_pending"):
                # Keep one durable decision target active. A second pending row
                # can make a spoken decision ambiguous, so do not create one.
                existing = self._provider.list_pending()
                if existing:
                    raise RuntimeError("another durable approval request is still pending")
            if request.interaction_ref is None:
                request = replace(request, interaction_ref=f"interaction-{uuid4().hex}")
            elif any(item[0].interaction_ref == request.interaction_ref for item in self._pending.values()):
                raise ValueError("interaction reference is already bound to another pending request")
            created = self._provider.create_request(request)
            self._pending[created.request_id] = (created, presentation)
            self._order.append(created.request_id)
            should_announce = self._active_id is None
            if should_announce:
                self._active_id = created.request_id
        if should_announce:
            try:
                self._announce(created, presentation)
            except Exception:
                self.cancel(created.request_id, "task_cancelled")
                raise
        return created

    def _announce(self, request: ApprovalRequest, presentation: ApprovalPresentation) -> None:
        reversible = "reversible" if presentation.reversible else "not readily reversible"
        disclosure = (
            "Information will leave this device. " + presentation.disclosure_preview
            if presentation.information_leaves_device
            else "No information will be sent externally."
        )
        coverage = (
            "Inspection coverage is partial; the review screen identifies the verified files and unavailable locations. "
            if not presentation.coverage_complete else ""
        )
        instruction = (
            f"Say '{presentation.exact_approval_phrases[0]}' to approve, or 'no' to decline."
            if self._require_exact_phrase and presentation.exact_approval_phrases
            else "Say 'yes, proceed' to approve this exact proposal, 'no' to deny, or 'show me' for details."
        )
        self._speak(
            f"Approval request for {presentation.operation_description}. "
            f"Target: {presentation.target_description}. {presentation.impact_summary} "
            f"This action is {reversible}. {coverage}{disclosure} "
            + instruction
        )

    def handle_recognition(
        self,
        text: str,
        *,
        interaction_ref: str | None,
        request_id: str | None,
        asr_reliability: float | None = None,
    ) -> ApprovalInteractionResult:
        """Handle one ASR turn captured for this exact active interaction.

        The current STT API exposes text only; no confidence score is invented.
        """
        with self._lock:
            if self._closed or self._active_id is None:
                return ApprovalInteractionResult(False, None, "")
            request, presentation = self._pending[self._active_id]
            pending_count = self._pending_count()
        if request_id != request.request_id or interaction_ref != request.interaction_ref:
            return ApprovalInteractionResult(False, None, "", request_id=request.request_id)

        try:
            current = self._provider.get_pending(request.request_id)
        except Exception:
            current = None
        if current is None or not self._same_scope(request, current):
            self._remove_local(request.request_id)
            return ApprovalInteractionResult(True, ApprovalDecisionType.AMBIGUOUS,
                                             "This approval is no longer active.", request.request_id,
                                             request.interaction_ref)
        if request.expires_at <= self._clock():
            try:
                self._provider.expire(self._clock())
            except Exception:
                log.exception("Could not persist approval expiry")
            return self._finish(replace(request, state=ApprovalState.EXPIRED), ApprovalDecisionType.AMBIGUOUS,
                                "This request expired. No action was authorized.")

        intent = self._interpret(text, presentation, exact_only=self._require_exact_phrase)
        if intent in {ApprovalDecisionType.AMBIGUOUS, None} or (
            pending_count != 1 and intent in {
                ApprovalDecisionType.APPROVE, ApprovalDecisionType.DENY,
                ApprovalDecisionType.MODIFY_PROPOSAL,
            }
        ):
            message = "I couldn't safely determine which request you mean. Please decide on the active request or cancel the others."
            self._ask_clarification(message)
            return ApprovalInteractionResult(True, ApprovalDecisionType.AMBIGUOUS, message,
                                            request.request_id, request.interaction_ref)
        if intent == ApprovalDecisionType.REQUEST_DETAILS:
            try:
                shown = bool(self._show_details and self._show_details(request, presentation))
            except Exception:
                log.exception("Could not open read-only approval inspection")
                shown = False
            message = (
                "The read-only review is open. This request remains pending."
                if shown else "Details are unavailable right now. This request remains pending."
            )
            self._speak(message)
            return ApprovalInteractionResult(True, intent, message, request.request_id, request.interaction_ref)
        if intent == ApprovalDecisionType.MODIFY_PROPOSAL:
            return self._modify(request, presentation, text)

        try:
            updated = self._provider.record_decision(ApprovalDecision(
                intent, request.request_id, request.interaction_ref, source="trusted_voice_handler",
            ))
        except Exception:
            self._ask_clarification("I couldn't record that decision safely. No action was authorized.")
            return ApprovalInteractionResult(True, ApprovalDecisionType.AMBIGUOUS,
                                            "Decision could not be recorded.", request.request_id,
                                            request.interaction_ref)
        response = (
            "I recorded approval for that exact proposal. The approved action has not been executed."
            if updated.state == ApprovalState.APPROVED
            else "I recorded your denial. Nothing was authorized."
        )
        return self._finish(updated, intent, response)

    @classmethod
    def _interpret(cls, text: str, presentation: ApprovalPresentation, *, exact_only=False) -> ApprovalDecisionType:
        if not isinstance(text, str) or not text.strip():
            return ApprovalDecisionType.AMBIGUOUS
        normalized = cls._normalize(text)
        if normalized in cls._DETAILS:
            return ApprovalDecisionType.REQUEST_DETAILS
        if normalized in cls._DENY:
            return ApprovalDecisionType.DENY
        if not exact_only and (normalized in cls._APPROVE or normalized in cls._YES):
            return ApprovalDecisionType.APPROVE
        if normalized in {cls._normalize(phrase) for phrase in presentation.exact_approval_phrases}:
            return ApprovalDecisionType.APPROVE
        if normalized in cls._NO:
            return ApprovalDecisionType.DENY
        if any(marker in normalized for marker in cls._MODIFICATION_MARKERS):
            return ApprovalDecisionType.MODIFY_PROPOSAL
        return ApprovalDecisionType.AMBIGUOUS

    @staticmethod
    def _normalize(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())

    @staticmethod
    def _same_scope(left: ApprovalRequest, right: ApprovalRequest) -> bool:
        fields = (
            "request_id", "task_id", "step_id", "execution_id", "action_id", "operation",
            "classification", "request_digest", "target_digest", "policy_version",
            "application_session_id", "interaction_ref", "expires_at",
        )
        return all(getattr(left, name) == getattr(right, name) for name in fields)

    def _pending_count(self) -> int:
        try:
            if hasattr(self._provider, "list_pending"):
                return len(self._provider.list_pending())
        except Exception:
            log.exception("Could not establish pending approval count")
            return 2  # Fail closed: never accept a decision with unknown ambiguity.
        with self._lock:
            return len(self._pending)

    def _modify(self, request, presentation, text):
        if self._revise_proposal is None:
            self.cancel(request.request_id, "user_interruption")
            message = "I invalidated the old proposal. A trusted revision builder is unavailable, so no revised proposal was created."
            self._speak(message)
            return ApprovalInteractionResult(True, ApprovalDecisionType.MODIFY_PROPOSAL,
                                            message, request.request_id, request.interaction_ref)
        try:
            revised = self._revise_proposal(request, presentation, text)
            if revised is None:
                raise ValueError("revision is not exact")
            new_request, new_presentation = revised
            if not isinstance(new_presentation, ApprovalPresentation):
                raise TypeError("revision builder returned an untrusted presentation")
            if not new_presentation.is_bound_to(new_request):
                raise ValueError("revision presentation is not bound to its exact request")
            if (new_request.request_id == request.request_id
                    or new_request.request_digest == request.request_digest
                    or new_request.application_session_id != self.application_session_id
                    or new_request.task_id != request.task_id
                    or new_request.state != ApprovalState.PENDING
                    or new_request.expires_at <= self._clock()):
                raise ValueError("revision is not a new exact proposal for the same task")
            new_request = replace(new_request, interaction_ref=f"interaction-{uuid4().hex}")
            persisted = self._provider.supersede(request.request_id, new_request)
            with self._lock:
                self._pending.pop(request.request_id, None)
                self._order = [rid for rid in self._order if rid != request.request_id]
                self._pending[persisted.request_id] = (persisted, new_presentation)
                self._order.append(persisted.request_id)
                self._active_id = persisted.request_id
            if self._show_details is not None:
                try:
                    # If a review window is already open, queue the exact new
                    # manifest so it cannot keep displaying the superseded one.
                    self._show_details(persisted, new_presentation)
                except Exception:
                    log.exception("Could not refresh the revised proposal inspection")
            try:
                self._announce(persisted, new_presentation)
            except Exception:
                self.cancel(persisted.request_id, "task_cancelled")
                raise
            return ApprovalInteractionResult(True, ApprovalDecisionType.MODIFY_PROPOSAL,
                                            "I prepared a new proposal. Please decide on that version.",
                                            request.request_id, request.interaction_ref, persisted.request_id)
        except ProposalClarificationRequired as exc:
            message = str(exc) or "Please clarify the exact supported file scope."
            self._ask_clarification(message)
            return ApprovalInteractionResult(True, ApprovalDecisionType.AMBIGUOUS,
                                             message, request.request_id, request.interaction_ref)
        except Exception:
            try:
                self.cancel(request.request_id, "user_interruption")
            except Exception:
                pass
            message = "I invalidated the old proposal. I couldn't safely prepare the requested revision."
            self._speak(message)
            return ApprovalInteractionResult(True, ApprovalDecisionType.MODIFY_PROPOSAL,
                                            message, request.request_id, request.interaction_ref)

    def _finish(self, request, decision, message):
        with self._lock:
            self._pending.pop(request.request_id, None)
            self._order = [rid for rid in self._order if rid != request.request_id]
            self._active_id = self._order[0] if self._order else None
            next_item = self._pending.get(self._active_id) if self._active_id else None
        self._notify_terminal(request)
        if next_item and not self._closed:
            self._announce(*next_item)
        elif message and not self._closed:
            self._speak(message)
        return ApprovalInteractionResult(True, decision, message, request.request_id, request.interaction_ref)

    def _notify_terminal(self, request):
        if self._on_terminal is None:
            return
        try:
            self._on_terminal(request)
        except Exception:
            # The approval audit is already durable; lifecycle tracking failure
            # must remain visible and must never be interpreted as dispatch.
            log.exception("Could not finalize the task after its approval decision")

    def _ask_clarification(self, text: str) -> None:
        (self._clarify or self._speak)(text)

    def _remove_local(self, request_id: str) -> None:
        with self._lock:
            self._pending.pop(request_id, None)
            self._order = [rid for rid in self._order if rid != request_id]
            self._active_id = self._order[0] if self._order else None

    def cancel(self, request_id: str, reason: str = "task_cancelled") -> bool:
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None:
                return False
            request = pending[0]
        try:
            self._provider.cancel(request_id, reason)
        except Exception:
            # A concurrent expiry/revocation/supersession may already have
            # ended this request. Remove local state only when durable state
            # confirms that it is no longer pending.
            try:
                current = self._provider.get_pending(request_id)
            except Exception:
                raise
            if current is not None:
                raise
            self._remove_local(request_id)
            return True
        with self._lock:
            self._pending.pop(request_id, None)
            self._order = [rid for rid in self._order if rid != request_id]
            was_active = self._active_id == request_id
            self._active_id = self._order[0] if self._order else None
            next_item = self._pending.get(self._active_id) if was_active and self._active_id else None
        self._notify_terminal(replace(request, state=ApprovalState.CANCELLED))
        if next_item and not self._closed:
            self._announce(*next_item)
        return True

    def cancel_active(self, reason: str = "user_interruption") -> bool:
        request_id = self.active_request_id
        return self.cancel(request_id, reason) if request_id else False

    def timeout(self, request_id: str) -> bool:
        return self.cancel(request_id, "interaction_timeout")

    def expire_due(self) -> int:
        """Expire due local requests without a timer thread or blocking wait."""
        now = self._clock()
        with self._lock:
            expired = [rid for rid in self._order if self._pending[rid][0].expires_at <= now]
            expired_requests = [self._pending[rid][0] for rid in expired]
        if not expired:
            return 0
        try:
            self._provider.expire(now)
        except Exception:
            log.exception("Could not persist due approval expirations")
            return 0
        active_expired = False
        with self._lock:
            for rid in expired:
                active_expired = active_expired or rid == self._active_id
                self._pending.pop(rid, None)
                self._order = [item for item in self._order if item != rid]
            self._active_id = self._order[0] if self._order else None
            next_item = self._pending.get(self._active_id) if active_expired and self._active_id else None
        for request in expired_requests:
            self._notify_terminal(replace(request, state=ApprovalState.EXPIRED))
        if active_expired:
            if next_item and not self._closed:
                self._announce(*next_item)
            elif not self._closed:
                self._speak("The approval request expired. No action was authorized.")
        return len(expired)

    def cancel_all(self, reason: str = "application_shutdown") -> None:
        with self._lock:
            ids = tuple(self._order)
            self._closed = True
        for request_id in ids:
            try:
                self.cancel(request_id, reason)
            except Exception:
                # Store failure remains visible in its own logs; no decision is granted.
                log.exception("Could not persist approval cancellation during shutdown")
