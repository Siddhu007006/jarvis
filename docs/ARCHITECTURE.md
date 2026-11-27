# Jarvis MK37 Architecture Audit

_Audited 2026-11-27; source tree unchanged during Phase 0/1._

```mermaid
flowchart TD
  UI[PyQt6 DynamicIsland] --> MAIN[main.py]
  MAIN --> BUS[EventBus + StateManager]
  MAIN --> CORE[JarvisEngine]
  MAIN --> MEM[ContextMemory]
  MAIN --> PM[ProcessMonitor]
  MAIN --> WAKE[WakeWordDetector]
  MAIN --> AUTO[AutomationEngine]
  MAIN --> WS[WorldState]
  MAIN --> TERM[TerminalObserver]
  MAIN --> A11Y[AccessibilityObserver]
  MAIN --> SW[ScreenWatcher]
  SW --> VISION[VisionEngine]
  VISION --> PRO[ProactiveAgent]
  CORE --> PROVIDERS[Groq / Gemini / Ollama providers]
  CORE --> STT[faster-whisper]
  CORE --> TTS[Kokoro / Edge TTS / SAPI]
  AUTO --> UICTRL[ui_controller]
  UICTRL --> LOW[win_automation]
```

## Subsystem inventory

| Area | Current owner | Observed responsibility | Audit finding |
|---|---|---|---|
| Desktop UI | `ui/dynamic_island.py` | Qt island and status feedback | Backend startup is moved off the Qt thread, but no runtime manager owns its lifetime. |
| Orchestration | `main.py`, `core/engine.py`, `core/events.py` | Starts event bus, engine, workers, voice loop | Startup is hand-wired in `main.py`; no central stop/restart coordinator. |
| Voice | `core/wake_word.py`, `core/stt.py`, `core/tts.py`, `core/stream_tts.py` | Vosk wake recognition, Whisper STT, Kokoro/Edge/SAPI TTS | Real log records 92.2% wake-word CPU; STT preloads on engine start. |
| Environment | `core/world_state.py`, observers, `screen/watcher.py` | Process/window/UI/terminal state and screen changes | Three WorldState loops plus 2s/3s pollers start immediately. |
| Vision | `screen/vision.py` | Transformers Moondream2 inference | It eager-loads at boot despite settings naming Ollama; it failed on installed Transformers compatibility. |
| Intelligence | `core/providers.py`, `core/llm_router.py` | Groq, Gemini, Ollama routing/tool calls | Provider configuration has uncommitted user changes; do not overwrite. |
| Automation | `core/automation.py`, `tools/ui_controller.py`, `tools/win_automation.py` | High-level controller and low-level Windows drivers | Intended hierarchy exists; lifecycle/cancellation ownership needs audit in Phase 8. |
| Memory | `core/memory.py`, `memory/manager.py` | Conversation/context storage | Separate names imply duplicate memory abstractions; no dedicated ResourceManager. |

## Startup and shutdown map

`main` creates UI, then a daemon startup thread. That thread initializes memory, process monitor, wake-word, and automation concurrently; then context/world state, terminal and accessibility observers, screen watcher, vision, proactive agent, and `JarvisEngine`.

Dependencies are: EventBus -> StateManager -> {memory, process monitor, wake, automation}; {process monitor, context manager} -> WorldState -> {terminal observer, accessibility observer, screen watcher}; screen watcher -> vision -> proactive agent. `JarvisEngine` is started independently after these.

There is no corresponding coordinated shutdown path in `main.py`: most workers are daemon threads, their `stop()` methods are not collected/owned there, and UI exit is not wired to ordered subsystem shutdown.

## Model and dependency inventory

- Configuration prefers Groq `qwen/qwen3.8-27b`; Ollama fallback is disabled and configured as `jarvis:latest`; vision settings name Ollama `moondream`.
- Source still imports Transformers/Torch Moondream2 and starts it at boot. The installed environment reports no package metadata for `transformers`, while the runtime log shows an incompatible Transformers import at vision load.
- Local resources include Kokoro ONNX (310.5 MiB) and voices (26.9 MiB). Faster-Whisper and Moondream cache locations were not safely enumerated in this audit.
- `pip check` passed. There is no discovered `pytest`/`tox`/`pyproject` test configuration.

