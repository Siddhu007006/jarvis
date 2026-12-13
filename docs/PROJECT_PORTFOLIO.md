# 1. Basic Information

**Project Name:**  
Jarvis – AI-Powered Autonomous Desktop Assistant (V5.1)

**Duration:**  
March 2024 – Present

**Project Type:**  
Personal Project

**Role:**  
Sole Developer

---

# 2. Problem Statement

**What problem does Jarvis solve?**

Standard AI assistants are locked inside browser tabs or chat windows. They cannot execute complex, multi-step actions across different desktop applications autonomously. Users need a hands-free, intelligent agent that can navigate the OS just like a human would.

Previous iterations of AI desktop assistants relied on a fragile "screenshot → Vision model → click coordinates" pipeline, causing hallucinated clicks, minimized-app failures, and extremely high latency (2–5 seconds per action). 

Jarvis V5.1 solves this by implementing a **Semantic-First Cognition Architecture** combined with a deterministic **5-Tier UI Automation Cascade**, allowing the AI to understand the state of the machine at the OS level (via the Windows Accessibility Tree) and interact with sub-50ms latency, falling back to vision only when absolutely necessary. It benefits power users, developers, and desktop workers who want a persistent, context-aware AI companion to automate workflows hands-free.

---

# 3. Tech Stack

- **Programming Languages**: Python 3.10+
- **Frameworks / Libraries**: PyQt6, asyncio, httpx
- **AI Models**: Llama 3 (via Groq), Gemini (Fallback), Ollama (Local Fallback), `moondream2` (Local Vision)
- **Desktop Automation**: `uiautomation`, `pywinauto`, `pywin32`, `pygetwindow`, `pyautogui`
- **Computer Vision**: `mss`, `imagehash`, `pytesseract` (OCR)
- **Speech Processing**: `vosk` (Wake Word), `faster-whisper` (STT), Kokoro-ONNX / `edge-tts` / `pyttsx3` (TTS)
- **APIs / Services**: Groq API, Google Gemini API
- **Developer Tools**: Git, pytest

---

# 4. Features

- **Local Voice Pipeline**: Wake-word detection (`vosk`), local GPU-accelerated STT (`faster-whisper`), and streaming TTS with sentence-level overlap (Kokoro-ONNX).
- **Semantic-First Cognition**: Real-time "World State" tracking active windows, focused controls, URLs, and clipboard without relying purely on screenshots.
- **5-Tier UI Automation Cascade**: Gracefully degrades from Accessibility Tree manipulation (Tier 1) to Keyboard Shortcuts, Win32 API, OCR, and finally Vision Model coordinate estimation (Tier 5).
- **Terminal Observer**: Semantically reads terminal text to instantly detect Build Failures, Python exceptions, Node errors, and Git Conflicts, powering proactive debugging.
- **Accessibility Observer**: Monitors for blocking UI changes like UAC permission dialogs, error popups, and file dialogs.
- **Validation Engine**: Deterministic state transition verification to ensure actions actually succeeded before proceeding to the next step.
- **DAG Execution Graph**: Directed Acyclic Graph-based execution model with fallback chains and typed recovery paths.
- **Proactive AI Agent**: Triggers spontaneous commentary when observing errors, completed tasks, or idle states based on screen/system context.
- **Dynamic Island UI**: Always-on-top, borderless PyQt6 interface that reacts to system state with smooth animations.
- **Persistent Context Memory**: Maintains conversation history and user preferences across sessions.
- **Global System Controls**: Hotkey activation, volume, media, sleep, lock, and screenshot capabilities.

---

# 5. Architecture / Workflow

```
User (Voice / Hotkey / UI)
   ↓
Vosk Wake Word / Whisper STT
   ↓
AI Command Interpreter (Groq / Gemini)
   ↓
Task Planner (DAG Execution Graph)
   ↓
Desktop Automation Engine (ui_controller.py)
   ├── Tier 1: Windows Accessibility Tree (uiautomation)
   ├── Tier 2: Keyboard Shortcuts
   ├── Tier 3: Win32 API Window Manipulation
   ├── Tier 4: OCR Text Matching
   └── Tier 5: Vision Coordinate Estimation (moondream2)
        ↓
Validation Engine (Verify State Transition)
   ↓
World State Engine (Terminal Observer / Accessibility Observer)
   ↓
Streaming LLM Response Generator 
   ↓
Kokoro-ONNX Local TTS (Sentence-level streaming)
   ↓
User
```

---

# 6. Your Contributions

- Designed a fully asynchronous, event-driven (Pub/Sub) software architecture to keep the UI responsive during heavy local AI inference.
- Engineered a **5-Tier UI Automation Cascade** that reduced UI interaction latency from ~3s down to ~10ms with a 98% success rate.
- Developed the **World State Engine**, moving the system from fragile image-based cognition to deterministic, semantic OS-level awareness.
- Implemented a **Terminal Observer** capable of parsing UIAutomation TextPatterns to proactively detect stack traces and compiler failures.
- Built a **DAG-based Execution Graph** replacing linear loops, enabling typed error recovery (e.g., re-focusing lost windows, escalating to OCR).
- Integrated a highly optimized streaming voice pipeline combining local `vosk` wake words, `faster-whisper` STT, and sentence-buffered `Kokoro-ONNX` TTS for sub-500ms response latency.
- Designed a floating, state-reactive PyQt6 "Dynamic Island" UI overlay.
- Wrote extensive unit test suites verifying semantic error extraction and state matching.
- Authored comprehensive technical documentation (PRD, TRD, Architecture, App Flow).

---

# 7. Technical Challenges

### Desktop Automation Reliability
- **Problem**: Standard automation tools rely on static coordinates or fragile image matching, causing failures when apps are minimized, moved, or updated.
- **Solution**: Built a 5-Tier orchestration layer (`ui_controller.py`) that prioritizes the Windows Accessibility Tree (UIA) to interact with UI elements programmatically (e.g., `InvokePattern`), regardless of window position.
- **Outcome**: Achieved a 95%+ success rate for autonomous UI interaction, reducing per-action latency to <50ms.

### AI Hallucination & Silent Failures
- **Problem**: The LLM would command a click, the tool would return "success", but the UI hadn't actually changed (e.g., clicking a disabled button).
- **Solution**: Developed a Validation Engine that enforces "State Transition Verification." The engine takes a scoped snapshot of the World State before execution and diffs it post-execution to mathematically prove the change occurred.
- **Outcome**: Eliminated silent failures, allowing the Execution Graph to accurately trigger fallback chains (e.g., switching from UIA to OCR) if the state didn't change.

### High Latency in Conversational Voice
- **Problem**: Waiting for the LLM to generate a full response before synthesizing speech resulted in a 2–3 second awkward delay.
- **Solution**: Implemented a sentence-level streaming buffer. The pipeline intercepts LLM tokens over SSE, detects sentence boundaries (`.!?`), and streams complete sentences to the local TTS engine while the LLM continues generating the rest.
- **Outcome**: Achieved sub-500ms first-word latency, creating a highly fluid and natural conversational experience.

### Proactive AI Spam
- **Problem**: Running a vision model on the screen at 1fps consumed massive CPU/GPU resources and caused the AI to randomly speak about irrelevant background changes.
- **Solution**: Implemented a 2-Tier Sufficiency Gate. The system first checks deterministic OS state. If insufficient, it uses `imagehash` to detect >25% perceptual changes before triggering the 1.8B vision model. Added a rate-limited Proactive Agent that scores observations (Critical vs Opinion).
- **Outcome**: Zero proactive spam, massive reduction in idle resource usage, and highly accurate interventions (e.g., speaking only when a stack trace is explicitly detected by the Terminal Observer).

---

# 8. Testing

- **Unit Testing**: Validated regex patterns, error extraction, and categorization logic for the Terminal/Accessibility observers using `pytest`.
- **Integration Testing**: Verified the pub/sub Event Bus communication between the UI, World State Engine, and LLM routers.
- **Manual Testing**: End-to-end testing of complex voice commands (e.g., "Open Notepad and type hello world") across varying window states (minimized, overlapping).
- **Automation Workflow Validation**: Ensured the DAG Execution Graph properly cascaded down the 5 tiers when simulating missing UI elements.
- **Error Recovery Testing**: Intentionally revoked window focus during execution to verify the Validation Engine correctly identified the failure and the Executor successfully recovered by refocusing.

---

# 9. Result

Jarvis successfully automates complex, multi-step desktop tasks using natural language, drastically reducing repetitive manual interactions. By pivoting from a pure vision-based approach to a deterministic semantic OS-level architecture, the system achieves sub-50ms interaction speeds and eliminates hallucinated actions. It provides contextual, proactive intelligence (such as spotting compiler errors in the terminal) and demonstrates a highly modular, event-driven foundation capable of supporting advanced multi-agent orchestration in the future.

---

# 10. Metrics

- **<50ms** average UI interaction latency (Tier 1 Accessibility Tree).
- **<500ms** first-word response latency in the voice pipeline.
- **5-Tier** graceful degradation cascade for resilient automation.
- **45+** regex patterns tracking 6 distinct error categories in the Terminal Observer.
- **50+** dialog classifications handled by the Accessibility Observer.
- **60+** Python modules spanning UI, Core Engines, Automation, and Vision logic.
- **100%** passing rate on unit test suites for semantic observers.
