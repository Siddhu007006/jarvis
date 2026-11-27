# MK37 Stability Roadmap

## Mandatory verification gate

No implementation unit is marked **COMPLETE** until its written acceptance criteria have passed under an equivalent workload. Before editing, record branch/status, affected files, dependencies, and acceptance criteria. After editing, record commands and inspected results for dependency/configuration/syntax/import/unit/integration/runtime checks as applicable; exercise the feature, not only its import. For resource work, capture before/after available RAM, committed memory, Jarvis working set/private bytes/thread count/CPU, and loaded local models. Test relevant recoverable failures and document unresolved risks, rollback commit, and all preserved user changes. Otherwise use **PARTIALLY COMPLETE** or **BLOCKED**.

## Ranked bottlenecks and reliability risks

1. **Critical — no resource governor.** Heavy model admission, queues, and observation loops have no common pressure policy.
2. **Critical — eager, incompatible vision path.** `VisionEngine` creates a Transformers Moondream loader at boot; logs show it fails and contradicts Ollama configuration.
3. **High — wake-word CPU.** A recorded 92.2% CPU sample requires repeatable profiling; it is not acceptable to mask it with an energy detector.
4. **High — missing coordinated shutdown.** Daemon workers have no owner in the entry point; repeated starts can leak subscriptions/workers.
5. **High — low available RAM baseline.** Only about 1.2 GiB remained available during audit, making concurrent STT/vision unsafe.
6. **Medium — polling fan-out.** WorldState (0.25/2/7s), terminal (3s), accessibility (2s), and watcher loops can duplicate observation.
7. **Medium — test gap.** No test framework/configuration was found; only syntax and dependency checks are currently available.

## Sequence and expected file scope

| Phase | Change | Expected files |
|---|---|---|
| 2 | Add ResourceManager, pressure states/hysteresis, model admission/unload contracts | `core/resource_manager.py`, `core/providers.py`, `core/stt.py`, `screen/vision.py`, `config/settings.template.json` |
| 3 | Add RuntimeManager with owned service registration, ordered stop/restart/timeouts | `core/runtime.py`, `main.py`, worker modules |
| 4 | Consolidate observer scheduling and bounded screenshot/event queues | `core/world_state.py`, observer modules, `screen/watcher.py`, `screen/proactive.py` |
| 5 | Profile/fix genuine Vosk wake recognition; defer Whisper; bound audio | `core/wake_word.py`, `core/stt.py`, `core/engine.py` |
| 6 | Route vision through the configured on-demand provider and remove duplicate active loader | `screen/vision.py`, `core/providers.py`, requirements only if proven necessary |
| 7 | Bound caches/history, HTTP clients, queues and worker cleanup | memory, event, TTS, provider modules |
| 8 | Enforce automation ownership, cancel/timeout/retry/verification semantics | `core/automation.py`, `tools/ui_controller.py`, execution modules |
| 9 | Connect pressure policy to every optional subsystem | runtime/resource/voice/vision/observer modules |
| 10 | Add repeatable tests, measured qualification and soak reports | `tests/`, `benchmarks/`, `docs/TEST_RESULTS.md` |

## Phase 2 progress — PARTIALLY COMPLETE

Implemented the first lifecycle guard in `core/resource_manager.py`: it observes available RAM and CPU through `psutil`, classifies NORMAL/MODERATE/HIGH/CRITICAL pressure with recovery cooldown/hysteresis, and serializes Jarvis-owned heavy work. `core/engine.py` now asks that manager before optional STT preloading; a real wake request still loads STT on demand. On the live host it correctly deferred preload at HIGH pressure (926 MiB available). Vision routing and model unloading remain pending Phase 2 work.

This is not complete: it has no equivalent before/after full-Jarvis workload measurement, no actual STT wake-to-transcription runtime exercise, and no recovery/restart validation. Those are now explicit acceptance criteria before the phase can be completed.

Uncommitted changes in `core/providers.py` and `requirements.txt` are user-owned and remain intact.

