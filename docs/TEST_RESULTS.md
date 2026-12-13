# Test Results

## Event delivery classification — Phase 3.1

| Producer site | Event | Classification | Loss/duplicate impact | Caller can wait? | Coalescing |
|---|---|---|---|---|---|
| `core/accessibility_observer.py:_check` | `DIALOG_DETECTED` | Best-effort observation | Missed notification may delay automation awareness; duplicate may repeat a warning. Caller is a 2s observer loop. | Bounded 50ms enqueue wait. | No; appearance is an edge transition. |
| `core/accessibility_observer.py:_check` | `DIALOG_DISMISSED` | Best-effort observation | Missed transition can leave stale dialog context; duplicate dismissal is confusing. | Bounded 50ms wait. | No; dismissal is an edge transition. |
| `core/terminal_observer.py:_check` | terminal/build/runtime error event | Best-effort notification | Missed observation delays proactive assistance; duplicate may repeat alert. | Bounded 50ms observer wait. | No; distinct errors may matter. |
| `core/execution_graph.py:run_graph` | `TASK_STARTED` | Critical lifecycle notification | Loss makes task tracking stale; duplicate start would be harmful. | Bounded 50ms task worker wait; rejection logged. | No; each task transition is distinct. |
| `core/execution_graph.py:run_graph` | `TASK_COMPLETED` | Critical lifecycle notification | Loss leaves task lifecycle incomplete; duplicate completion would be harmful. | Bounded 50ms task worker wait; rejection logged. | No. |
| `core/verification.py:verify` | `VALIDATION_PASSED/FAILED` | Critical result notification | Loss hides the verification outcome; duplicate can misrepresent completion. | Bounded 50ms execution worker wait; rejection logged. | No. |
| `core/world_state.py:_emit_domain_events` | window/control/browser/clipboard/workflow/running-app domain transitions | Best-effort observation | Missed state update can make context stale; duplicates add stale work. | Bounded 50ms observer wait. | Not enabled: consumers and transition history do not prove replacement is safe. |

Async dispatcher stays one-worker FIFO. Submission is bounded (50ms default); rejected submissions return `False`, increment `rejected`, and log at rejection. Producers now inspect that result. No event is coalesced or retried, avoiding duplicate delivery and reorder.

## Phase 3.1 event delivery reliability — PARTIALLY COMPLETE

### Implementation and producer handling

Changed `core/events.py` telemetry to expose queue depth/capacity, accepted/rejected submissions, completed count, handler failures, queue wait totals/max, handler duration totals/max, maximum queue depth, active workers, and pending events after shutdown timeout. All async producers now check the boolean submission result. Observer producers increment rejection counters and log event identity; task and validation producers log rejected lifecycle outcomes. No producer retries or coalesces events.

### Lifecycle and head-of-line verification

`main.py` calls `_stop_runtime()` in `finally` after the Qt loop exits. Controlled tests cover normal and exceptional returns from this cleanup path. EventBus tests cover a slow handler blocking a later event (FIFO head-of-line behavior), queue saturation, handler exception isolation, pending work at shutdown timeout, successful drain, repeated start/stop, and no remaining worker after successful stop.

### Executed checks

| Check | Result |
|---|---|
| Full repository test discovery | PASS — 33/33 |
| Syntax parsing | PASS — 68 Python files |
| `pip check` | PASS — no broken requirements |
| `git diff --check` | PASS |
| Controlled RuntimeManager/EventBus start-stop smoke | PASS in tests |
| Controlled Qt-loop cleanup helper, normal and exceptional path | PASS |
| Actual interactive Qt desktop exit | NOT RUN |

### Finalization trace — direct delivery and lifecycle

All six producer paths were traced to subscribers and operation returns. In the current repository, none of these six event families has a registered consumer: task lifecycle events are not subscribed; `VALIDATION_*`, dialog, terminal, and WorldState domain events also have no subscriptions. Their producers maintain or return actual operation state independently (execution graph summary/result, validation result, observer state, and WorldState snapshot). Therefore these async messages are best-effort observability notifications, are not required to survive restart, and are not acknowledgements for command execution. If enqueue rejects, the producer logs the rejection (and observer producers increment `events_rejected`); task/validation callers still receive their operation result. No retry occurs, so duplicate actions cannot result from a retry. No coalescing is used.

| Producer function | Event family and consumer trace | Delivery classification | Rejection effect |
|---|---|---|---|
| `AccessibilityObserver._check` | `DIALOG_DETECTED`, `DIALOG_DISMISSED`; no bus subscribers; observer retains current dialog state. | Best-effort observation | Logs and increments `events_rejected`; observation state still updates. |
| `TerminalObserver._check` | `TERMINAL_ERROR_DETECTED`, `BUILD_FAILED`, `RUNTIME_EXCEPTION`; no bus subscribers; terminal observer state/cooldowns update locally. | Best-effort notification | Logs and increments `events_rejected`; no command result is lost. |
| `run_graph` | `TASK_STARTED`, `TASK_COMPLETED`; no bus subscribers; graph result is returned to `execute_plan`. | Best-effort lifecycle telemetry | Logs rejection; graph execution and returned summary remain authoritative. |
| `ValidationEngine.verify_action` | `VALIDATION_PASSED/FAILED`; no bus subscribers; verification result is returned directly. | Best-effort telemetry | Logs rejection; returned validation result is unchanged. |
| `WorldState._emit_domain_events` | six domain change events; no bus subscribers; current truth remains in WorldState snapshot. | Best-effort observation | Logs rejection; snapshot remains authoritative. |

### Actual application lifecycle smoke

Executed `main.main()` under an automated controlled harness: mocked `DynamicIslandQt` returned normally from `run()`, `_start_engine` was stubbed, and the singleton EventBus was registered with RuntimeManager. `main()`'s `finally` stopped the manager; assertions confirmed runtime state `STOPPED` and zero active EventBus workers. This verifies the real `main()` cleanup branch with a fake widget, not actual PyQt window creation, interactive close, or the native Qt event loop. Exceptional `run()` exit remains covered by the focused cleanup-helper unit test. Repeated EventBus lifecycle tests confirm one worker per run and zero after successful stop.

### Limitations

Queue saturation remains an explicit rejected delivery after the bounded enqueue wait, with producer-side reporting. All audited async events are currently non-critical telemetry/observations and have independent authoritative state/results; if a future consumer makes any event correctness-critical, it must be migrated to an acknowledged operation API before being treated as critical. A slow subscriber causes FIFO head-of-line blocking by design. If shutdown expires while that subscriber is stuck, the worker remains alive and visible as pending; Python threads are not force-terminated. Native interactive GUI exit is not tested. Phase 3.1 remains partially complete pending actual interactive GUI lifecycle verification.

## 2026-11-27 — Phase 0/1 audit

| Check | Result | Evidence |
|---|---|---|
| Git preservation | PASS | Began on a dirty worktree; retained all user changes and created `codex/mk37-phase0-audit`. |
| Python dependency consistency | PASS | `.venv` `pip check`: `No broken requirements found`. |
| Python syntax sweep | PASS | AST parsing passed for all 62 tracked Python source files, excluding `.venv`. |
| Vision startup | FAIL | `jarvis_test.log`: `No module named 'transformers.modeling_attn_mask_utils`. |
| Wake-word CPU | FAIL / needs controlled reproduction | `jarvis_test.log`: 92.2% versus target <3%. |
| Unit/integration suite | NOT AVAILABLE | No test suite/configuration discovered. |
| ResourceManager admission | PASS | Controlled normal-pressure smoke test verified exclusive heavy-work ownership; a live sample classified 926 MiB available as HIGH and deferred optional preload. |
| Changed-source syntax | PASS | `core/resource_manager.py` and `core/engine.py` AST parsed; `git diff --check` found no whitespace errors. |

## Phase 2 resource guard — PARTIALLY COMPLETE

| Required evidence | Status | Actual result |
|---|---|---|
| Pre-change branch/status and file review | PASS | Inspected `codex/mk37-phase0-audit`, preserved unrelated dirty files, reviewed `core/engine.py`, `core/stt.py`, `screen/vision.py`, `core/events.py`, and settings. |
| Defined acceptance criteria | PARTIAL | Admission behavior and syntax were checked; full runtime, failure recovery, and equivalent workload criteria were not defined/executed before coding. |
| Dependency/configuration validation | PASS | `pip check` passed; live `psutil` sample succeeded. |
| Unit exercise | PASS | Controlled admission and exclusive-owner smoke checks passed. |
| Integration/runtime feature exercise | NOT RUN | Jarvis was not launched after the change; STT preload deferral was not observed through the running engine. |
| Before/after resource comparison | NOT RUN | No equivalent Jarvis workload before/after pair exists. |
| Failure/recovery suite | NOT RUN | Ollama/Groq/microphone/vision/worker/restart paths were not exercised for this unit. |
| Rollback | AVAILABLE | `git revert 7b2aa9f` after committing the protocol update, or switch to the parent commit. |

## Phase 2.2 vision lifecycle — PARTIALLY COMPLETE

### Files modified

- `screen/vision.py` — removes the eager Transformers/Moondream loader; defers image encoding and configured-provider calls until an event/request, protects them with ResourceManager, and turns provider failures into recoverable responses.
- `core/providers.py` — adds the configured `vision_describe` abstraction and optional Ollama `keep_alive`/timeout parameters. Vision sends `keep_alive: "0"`.
- `config/settings.template.json` — documents `vision_timeout_seconds`.
- `tests/test_vision_lifecycle.py` — six focused lifecycle tests.

### Executed evidence

| Check | Result | Evidence |
|---|---|---|
| Constructor/import does not load Transformers | PASS | Direct import/construct check and lifecycle test passed. |
| Configured model and unload request | PASS (mocked transport) | Test asserted configured `moondream:test`, timeout propagation, and `keep_alive: "0"`; the official Ollama generate API documents `0` as immediate unload. |
| Meaningful event/request gate | PASS | Existing WorldState gate remained; `VisionEngine` has no constructor loader and only calls provider from `_describe`. |
| HIGH and CRITICAL pressure | PASS (controlled) | Both states deferred visual analysis in the lifecycle test. |
| STT/vision concurrency | PASS (controlled) | An acquired STT heavy-work owner deferred vision. |
| Timeout/unavailable/missing frame | PASS | Controlled tests return recoverable results; a real localhost request returned `ConnectionError` because port 11434 refused it. |
| Real screenshot capture | PASS | `ScreenWatcher.capture_now()` captured a 1920x1080 frame. |
| Real screenshot-to-description | BLOCKED | Ollama service is not running, so the real captured frame cannot be submitted to the configured `moondream` model. |
| Real model unload verification | BLOCKED | Requires a successful local generation and `/api/ps` observation. |
| Equivalent before/during/after RAM measurement | BLOCKED | Requires successful visual inference; no model was loaded in this environment. |
| Tests | PASS | `python -B -m unittest tests.test_vision_lifecycle -v`: 6/6 passed. |
| Syntax/dependencies/configuration | PASS | Targeted AST parsing, `pip check`, and BOM-aware JSON parsing passed. |

### Unresolved requirements and rollback

The configured endpoint `http://localhost:11434` is unavailable, and `ollama --version` reports client 0.33.3 with no running instance. Do not mark this phase complete until the service is started, the configured `moondream` model is present, a real screenshot succeeds, `/api/ps` confirms unload, and equivalent resource samples are captured. Roll back the implementation commit with `git revert <phase-2.2-commit>`; no user-owned changes are included in that commit.

## Rollback strategy

The current rollback point is branch `codex/mk37-phase0-audit`. Each coherent phase will be tested and committed separately only after observed results are documented. Never reset or overwrite the pre-existing uncommitted provider, dependency, backup, or portfolio changes.

## MK37 Stage 1B — real workload benchmark execution (PARTIALLY COMPLETE)

### Actual runs

- Executed `python -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stopped_run_1.jsonl`, then the same command for `stopped_run_2.jsonl` and `stopped_run_3.jsonl`.
- Result: 3 completed runs, 60 samples each (180 total), no Jarvis PID; normal desktop applications were left running.
- Aggregate stopped baseline: available RAM median 1.649 GiB (P05 1.112, P95 1.792, min 1.005, max 1.869); commit median 26.461 GiB / 30.853 GiB limit (85.763%; range 84.901–91.745%); total CPU median 29.4% (range 7.9–70.4%).
- Windows `GetPerformanceInfo` commit data worked. PDH paging rates and pagefile usage remained unavailable, represented as null. These are system-wide baseline readings, not Jarvis attribution.

### Blocked workload evidence

Jarvis idle, wake-word, voice, screen/vision, automation, and combined scenarios were **BLOCKED**, not passed. Source inspection showed `main.py` starts `JarvisEngine`, whose `run()` launches STT preload asynchronously. `ResourceManager` defers heavy work only in HIGH/CRITICAL states; the measured available-memory range straddles its 1.5 GiB HIGH threshold, with 1.005 GiB minimum and 85.763% median commit. Starting the assistant could therefore load faster-whisper with insufficient headroom. No Jarvis, Ollama, Moondream, microphone, screenshot inference, or automation workload was started. The detailed decision and raw-file paths are in `benchmarks/RESOURCE_BENCHMARK_STAGE1B.md`.

### Validation and limitations

- Raw JSONL: 3 baseline files under `benchmarks/results/`.
- No idle/active task percentiles, Jarvis process tree metrics, task recovery, or worker accumulation evidence exists yet.
- Stage 1B remains partially complete until those scenarios can be safely run. Do not compare the workstation baseline with historical values as an optimization result.

