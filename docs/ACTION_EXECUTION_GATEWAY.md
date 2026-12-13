# Action Execution Gateway

## Scope

`core.action_gateway.ActionExecutionGateway` is the backend-neutral interface.
`LocalActionExecutionGateway` is the SQLite-backed local implementation. The
gateway checks a durably stored task and active execution attempt, lifecycle
state, cancellation flag, owner, fencing token, expected version, authorization
reference, declared step, dependency completion, trusted action policy, and any
required scoped approval before it invokes a callback.

The gateway is an execution boundary, not a task scheduler or lifecycle
authority. `TaskLifecycleAdapter` remains responsible for task transitions. The
local fencing token is persisted metadata and does not provide distributed or
OS-level fencing.

## Action policy discovered in the current registration

`core.tools.TOOL_DECLARATIONS` is the model-facing registration list. Every
registered name defaults to `UNKNOWN`; the application policy selectively
classifies only operations whose current implementation has a bounded meaning.
Dynamic sub-actions are classified by trusted application code, never by
planner-supplied classification fields.

| Registered operation | Trusted classification |
| --- | --- |
| `open_app`, `close_app` | `IRREVERSIBLE`; opening may terminate a detected ghost process and closing can lose unsaved work |
| `system_control` | `READ_ONLY` for battery, system info, volume read; `REVERSIBLE` for volume/brightness/Wi-Fi changes; `IRREVERSIBLE` for screenshot file creation, power, lock, and media actions; otherwise `UNKNOWN` |
| `sleep_jarvis` | `REVERSIBLE` |
| `web_search` | `DATA_DISCLOSURE`; sends the query to DuckDuckGo and can open a browser fallback |
| `file_manager` | `UNKNOWN`; it opens Explorer before acting and also supports broad file mutation |
| `screen_vision` | `DATA_DISCLOSURE`; current Engine reads active-window context |
| `run_command` | `UNKNOWN`; arbitrary PowerShell command surface |
| `type_text` | `UNKNOWN`; target application and resulting effect are not constrained |
| `clipboard` | `DATA_DISCLOSURE` for read/paste; `IRREVERSIBLE` for write/copy; otherwise `UNKNOWN` |
| `save_memory` | `UNKNOWN`; persistent personal-data write without a matching reversible operation |
| `computer_control` | `READ_ONLY` for wait; `REVERSIBLE` for focus/move/scroll; `IRREVERSIBLE` for screenshot file creation; other actions `UNKNOWN` |
| `agent_task` | Not a leaf action; orchestration is not directly invocable through the gateway |
| `shutdown_jarvis` | `IRREVERSIBLE` |
| `ui_control` | `READ_ONLY` for window/element listing; `DATA_DISCLOSURE` for text extraction; `REVERSIBLE` for focus; other actions `UNKNOWN` |
| `click_element`, `type_into` | `UNKNOWN`; generic UI controls can trigger consequential effects |
| `set_volume_precise` | `REVERSIBLE` |

The legacy `AutomationEngine` action table also includes `focus_window`,
`browser_open`, `key_press`, `mouse_click`, `mouse_move`, `scroll`,
`screenshot`, `file_create`, and `window_manage`. Its public `execute()` now
requires an application-supplied gateway executor and refuses to invoke handlers
when none is supplied. The current `main.py` construction supplies no adapter;
repository inspection found no production call site that executes this instance.

## Approval and authorization

No compatible application approval provider exists. The existing spoken
`confirmed` check for shutdown/restart is not tied to a task, operation, target,
digest, expiry, or revocation state, so it is not accepted as approval. The
production default denies every `REVERSIBLE` or `IRREVERSIBLE` action. An
`ApprovalProvider` must return a still-valid approval matching the task,
operation, full request digest, and target digest before those actions can run.
No UI approval flow is introduced here.

The current UI has no safe exact-action approval interface: its modal is for
initial API-key setup, and spoken confirmation is not bound to the approved
task, target, digest, expiration, or one-time consumption. Production therefore
remains fail-closed. `DATA_DISCLOSURE` is distinct from mutability and also
requires scoped approval. This blocks web queries, screen context, clipboard
reads, and UI text extraction from dispatching without an approval provider.
Approval providers used by unit tests are not configured by the application.

For the local Engine, a task's `local-request:<opaque-id>` authorization
reference represents the current user request and the owner is `local-device`.
This is trusted in-process metadata, not cryptographic user identity. It is
limited to the local-device execution plane. A later user-identity provider is
needed for stronger authorization.

## Ledger and retry behavior

The store schema migrates from v1 to v2 without dropping records. The action
ledger stores task/step/execution IDs, a deterministic idempotency key, trusted
classification, SHA-256 request digest, authorization decision, optional
approval reference, status, opaque result reference, timestamps, and explicit
reconciliation outcome/evidence reference. It does not store raw tool
arguments, prompts, credentials, screenshots, results, or user documents.

The only new-dispatch sequence is:

`PREPARED -> IN_FLIGHT -> CONFIRMED`

An exception or unconfirmed consequential result after dispatch begins becomes
`UNKNOWN_REQUIRES_RECONCILIATION`. The same idempotency key is then blocked. A
confirmed or reconciled key is returned as already handled and is never invoked
again. After process restart, a confirmed result body is intentionally
unavailable; the gateway returns the opaque reference/status instead of
re-executing the action. Third-party systems may not offer transactions, so this
is controlled duplicate prevention, not an exactly-once guarantee.

Reconciliation accepts an explicit outcome and opaque evidence reference and
records who made the decision and when. It does not verify the referenced
evidence, retry the action, or transition the parent task to success. The
caller must provide actual evidence; a caller-supplied outcome alone is not
proof.

## Integrated and remaining invocation paths

`JarvisEngine._execute_tool_local()` routes direct user-facing tool calls
through a durably tracked one-action task. `agent_task` remains an orchestration
entry point; its primary, fallback, and graph focus helper calls receive a
step ID and enter the gateway through the typed execution graph. The legacy
`AutomationEngine.execute()` path fails closed without an injected gateway
adapter.

The low-level functions in `actions/`, `tools/`, and the standalone
`benchmarks/navigation_benchmark.py` remain importable Python APIs and some
benchmark routines call them directly. Python module boundaries are not an OS
sandbox; code that directly imports those helpers can bypass this gateway. No
current application runtime call site was found for the benchmark routines,
but those scripts are outside this gateway's enforcement boundary. They must
not be described as protected execution paths.

## Verification limits

Tests use temporary SQLite databases and fake tools/providers. No real
consequential action is performed, and no production approval provider exists.
The Engine/executor integration is exercised with fake validation results and a
fake read-only tool result; it is not an interactive GUI test. Request digests
are one-way hashes, but low-entropy arguments can still be guessed offline; the
ledger should not be treated as a general secret store.
