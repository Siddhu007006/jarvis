# Test Results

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

## Rollback strategy

The current rollback point is branch `codex/mk37-phase0-audit`. Each coherent phase will be tested and committed separately only after observed results are documented. Never reset or overwrite the pre-existing uncommitted provider, dependency, backup, or portfolio changes.

