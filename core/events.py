"""
core/events.py — Centralized Event Bus for Jarvis.

Every component communicates through this bus. UI, voice, engine, and
automation layers all react to events independently — no direct coupling.

Architecture concept: Observer/Pub-Sub pattern.
  - Components call `emit(event, data)` to broadcast events
  - Other components call `on(event, callback)` to subscribe
  - Events are dispatched synchronously on the caller's thread
  - Thread-safe via a lock on the subscriber dict

Example events (from the blueprint):
  LISTENING_STARTED, PROCESSING_STARTED, SPEAKING_STARTED,
  OPENING_CHROME, ERROR_OCCURRED, STATE_CHANGED, etc.
"""

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Any
from collections import defaultdict
from enum import Enum, auto

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Subscription:
    """Handle for one EventBus subscription."""

    event: str
    callback: Callable
    token: int


# ── Event Types ───────────────────────────────────────────────

class Event(str, Enum):
    """All system events. Using str+Enum so values are readable strings."""

    # State transitions
    STATE_CHANGED       = "STATE_CHANGED"

    # Voice pipeline
    WAKE_WORD_DETECTED  = "WAKE_WORD_DETECTED"
    LISTENING_STARTED   = "LISTENING_STARTED"
    LISTENING_STOPPED   = "LISTENING_STOPPED"
    SPEECH_RECOGNIZED   = "SPEECH_RECOGNIZED"

    # AI processing
    PROCESSING_STARTED  = "PROCESSING_STARTED"
    PROCESSING_COMPLETE = "PROCESSING_COMPLETE"

    # Speaking
    SPEAKING_STARTED    = "SPEAKING_STARTED"
    SPEAKING_FINISHED   = "SPEAKING_FINISHED"
    SPEECH_OUTPUT_LEVEL = "SPEECH_OUTPUT_LEVEL"
    SPEAK_TEXT_UPDATED  = "SPEAK_TEXT_UPDATED"

    # Automation
    ACTION_STARTED      = "ACTION_STARTED"
    ACTION_COMPLETE     = "ACTION_COMPLETE"
    ACTION_FAILED       = "ACTION_FAILED"

    # System
    ERROR_OCCURRED      = "ERROR_OCCURRED"
    NOTIFICATION        = "NOTIFICATION"
    SLEEP_TOGGLED       = "SLEEP_TOGGLED"
    DEACTIVATE_REQUESTED = "DEACTIVATE_REQUESTED"
    SHUTDOWN            = "SHUTDOWN"

    # Screen awareness (V4)
    SCREENSHOT_TAKEN    = "SCREENSHOT_TAKEN"
    SCREEN_ANALYZED     = "SCREEN_ANALYZED"

    # Screen awareness (V5 — watcher + vision + proactive pipeline)
    SCREEN_CHANGED          = "SCREEN_CHANGED"          # perceptual hash diff > 25%
    SCREEN_CONTEXT_UPDATED  = "SCREEN_CONTEXT_UPDATED"  # moondream2 described new screen
    VISION_READY            = "VISION_READY"            # vision model loaded
    PROACTIVE_TRIGGER       = "PROACTIVE_TRIGGER"       # proactive agent decides to speak

    # Streaming pipeline (V5)
    LLM_TOKEN_RECEIVED  = "LLM_TOKEN_RECEIVED"          # per-token event for streaming

    # UI Automation (V5)
    ELEMENT_FOUND       = "ELEMENT_FOUND"               # uiautomation located a UI element

    # Memory
    CONTEXT_UPDATED     = "CONTEXT_UPDATED"

    # UI Interaction (Phase 1 — Dynamic Island)
    HOVER_ENTERED       = "HOVER_ENTERED"
    HOVER_EXITED        = "HOVER_EXITED"
    DRAGGING_STARTED    = "DRAGGING_STARTED"
    DRAGGING_ENDED      = "DRAGGING_ENDED"
    QUICK_ACTION        = "QUICK_ACTION"

    # Validation (Phase 7 — Verification loops)
    VALIDATION_PASSED   = "VALIDATION_PASSED"
    VALIDATION_FAILED   = "VALIDATION_FAILED"

    # Process awareness (Phase 6 — Execution engine)
    PROCESS_DETECTED    = "PROCESS_DETECTED"
    PROCESS_CLOSED      = "PROCESS_CLOSED"

    # World State domain events (V5.1 — granular, not generic)
    # Concept: Each domain emits its own event so subscribers only
    # react to changes in their specific domain of interest.
    # This replaces a noisy WORLD_STATE_UPDATED catch-all.
    WINDOW_CHANGED         = "WINDOW_CHANGED"           # active_title or active_exe changed
    ACTIVE_CONTROL_CHANGED = "ACTIVE_CONTROL_CHANGED"   # focused control changed
    BROWSER_URL_CHANGED    = "BROWSER_URL_CHANGED"       # browser URL changed
    CLIPBOARD_CHANGED      = "CLIPBOARD_CHANGED"         # clipboard content changed
    WORKFLOW_CHANGED       = "WORKFLOW_CHANGED"           # primary workflow changed
    RUNNING_APPS_CHANGED   = "RUNNING_APPS_CHANGED"      # running apps list changed

    # Terminal awareness (FIX 1A — semantic terminal monitoring)
    TERMINAL_ERROR_DETECTED = "TERMINAL_ERROR_DETECTED"  # error pattern found in terminal
    BUILD_FAILED            = "BUILD_FAILED"             # build/compilation failure detected
    RUNTIME_EXCEPTION       = "RUNTIME_EXCEPTION"        # runtime crash/panic detected

    # Accessibility awareness (FIX 1B — dialog/modal detection)
    DIALOG_DETECTED         = "DIALOG_DETECTED"          # new dialog/modal appeared
    DIALOG_DISMISSED        = "DIALOG_DISMISSED"         # dialog/modal was closed

    # Task lifecycle
    TASK_STARTED        = "TASK_STARTED"
    TASK_COMPLETED      = "TASK_COMPLETED"


# ── Event Bus ─────────────────────────────────────────────────

class EventBus:
    """
    Thread-safe publish/subscribe event bus.

    Concept: Observer/Pub-Sub pattern — the backbone of Jarvis's
    architecture. Every component communicates through this bus,
    preventing direct coupling between modules.

    Usage:
        bus = EventBus()
        bus.on(Event.WAKE_WORD_DETECTED, lambda data: print("Wake!"))
        bus.emit(Event.WAKE_WORD_DETECTED, {"confidence": 0.95})
    """

    def __init__(self, worker_count: int = 1, queue_capacity: int = 128,
                 enqueue_timeout_s: float = 0.05):
        if worker_count < 1 or queue_capacity < 1 or enqueue_timeout_s < 0:
            raise ValueError("worker_count and queue_capacity must be positive; enqueue timeout cannot be negative")
        self._subscribers: dict[str, list[Callable]] = defaultdict(list)
        self._lock = threading.RLock()
        self._subscriptions: dict[tuple[str, Callable], Subscription] = {}
        self._next_subscription_token = 1
        self._worker_count = worker_count
        self._queue_capacity = queue_capacity
        self._enqueue_timeout_s = enqueue_timeout_s
        self._queue: queue.Queue = queue.Queue(maxsize=queue_capacity)
        self._workers: list[threading.Thread] = []
        self._stop_event = threading.Event()
        self._started = False
        self._metrics = {"accepted": 0, "rejected": 0, "dispatched": 0,
                         "handler_errors": 0, "max_queue_depth": 0,
                         "queue_wait_total_s": 0.0, "queue_wait_max_s": 0.0,
                         "handler_duration_total_s": 0.0,
                         "handler_duration_max_s": 0.0,
                         "pending_after_shutdown_timeout": 0}

    def on(self, event: str, callback: Callable) -> Subscription:
        """Subscribe once and return an idempotent unsubscribe handle."""
        with self._lock:
            key = (event, callback)
            if key in self._subscriptions:
                return self._subscriptions[key]
            handle = Subscription(event, callback, self._next_subscription_token)
            self._next_subscription_token += 1
            self._subscriptions[key] = handle
            self._subscribers[event].append(callback)
            return handle

    def off(self, event: str | Subscription, callback: Callable = None) -> None:
        """Unsubscribe by handle or by the legacy (event, callback) pair."""
        with self._lock:
            if isinstance(event, Subscription):
                key = (event.event, event.callback)
                if self._subscriptions.get(key) != event:
                    return
                event, callback = event.event, event.callback
            key = (event, callback)
            handle = self._subscriptions.pop(key, None)
            if handle is None:
                return
            try:
                self._subscribers[event].remove(callback)
            except ValueError:
                pass
            if not self._subscribers[event]:
                self._subscribers.pop(event, None)

    def emit(self, event: str, data: Any = None) -> None:
        """
        Broadcast an event to all subscribers synchronously.

        Exceptions in callbacks are caught and logged to prevent
        one broken subscriber from crashing the whole system.
        """
        with self._lock:
            callbacks = list(self._subscribers.get(event, []))

        for cb in callbacks:
            try:
                cb(data)
            except Exception as e:
                with self._lock:
                    self._metrics["handler_errors"] += 1
                log.error("Event handler error [%s]: %s", event, e, exc_info=True)

    def emit_async(self, event: str, data: Any = None, timeout: float = None) -> bool:
        """
        Broadcast an event on a background thread (non-blocking).

        Use this for events emitted from the UI paint thread or
        time-critical paths where subscriber callbacks should not
        block the caller.
        """
        if timeout is None:
            timeout = self._enqueue_timeout_s
        if timeout < 0:
            raise ValueError("timeout cannot be negative")
        with self._lock:
            if not self._started or self._stop_event.is_set():
                self._metrics["rejected"] += 1
                log.warning("Async event rejected while dispatcher is stopped: %s", event)
                return False
        try:
            queued_at = time.monotonic()
            self._queue.put((event, data, queued_at), timeout=timeout)
        except queue.Full:
            with self._lock:
                self._metrics["rejected"] += 1
            log.error("Async event queue saturated; rejected event %s", event)
            return False
        with self._lock:
            self._metrics["accepted"] += 1
            self._metrics["queue_wait_total_s"] += max(0.0, time.monotonic() - queued_at)
            self._metrics["max_queue_depth"] = max(
                self._metrics["max_queue_depth"], self._queue.qsize()
            )
        return True

    def start(self, stop_event: threading.Event = None) -> None:
        """Start a fixed worker set. Repeated starts are harmless."""
        with self._lock:
            if self._started:
                return
            self._stop_event.clear()
            self._workers = [
                threading.Thread(target=self._worker, name=f"event-dispatch-{i}", daemon=True)
                for i in range(self._worker_count)
            ]
            self._started = True
            for worker in self._workers:
                worker.start()

    def request_stop(self) -> None:
        """Request worker shutdown after accepted events are drained."""
        self._stop_event.set()

    def join(self, timeout_s: float) -> bool:
        """Wait within one bounded deadline; return whether all workers stopped."""
        deadline = time.monotonic() + max(0.0, timeout_s)
        for worker in list(self._workers):
            worker.join(max(0.0, deadline - time.monotonic()))
        stopped = not any(worker.is_alive() for worker in self._workers)
        if not stopped:
            with self._lock:
                self._metrics["pending_after_shutdown_timeout"] = self._queue.qsize()
        if stopped:
            with self._lock:
                self._started = False
                self._workers.clear()
        return stopped

    def stop(self, timeout_s: float = 5.0) -> bool:
        """Stop and drain accepted work, bounded by ``timeout_s``."""
        self.request_stop()
        return self.join(timeout_s)

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {**self._metrics, "completed": self._metrics["dispatched"],
                    "queue_depth": self._queue.qsize(),
                    "queue_capacity": self._queue_capacity,
                    "worker_count": self._worker_count,
                    "active_workers": sum(worker.is_alive() for worker in self._workers),
                    "started": self._started,
                    "accepting": self._started and not self._stop_event.is_set()}

    def _worker(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=0.05)
            except queue.Empty:
                if self._stop_event.is_set():
                    return
                continue
            try:
                event, data, queued_at = item
                queue_wait = max(0.0, time.monotonic() - queued_at)
                started_at = time.monotonic()
                self.emit(event, data)
                duration = max(0.0, time.monotonic() - started_at)
                with self._lock:
                    self._metrics["dispatched"] += 1
                    self._metrics["queue_wait_max_s"] = max(self._metrics["queue_wait_max_s"], queue_wait)
                    self._metrics["handler_duration_total_s"] += duration
                    self._metrics["handler_duration_max_s"] = max(self._metrics["handler_duration_max_s"], duration)
            except Exception:
                log.exception("Async event dispatch failed")
            finally:
                self._queue.task_done()

    def clear(self) -> None:
        """Remove subscriptions without changing dispatcher lifecycle."""
        with self._lock:
            self._subscribers.clear()
            self._subscriptions.clear()



# ── Singleton Bus ─────────────────────────────────────────────

_bus = EventBus()

def get_bus() -> EventBus:
    """Get the global event bus singleton."""
    return _bus
