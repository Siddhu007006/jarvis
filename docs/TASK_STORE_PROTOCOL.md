# MK37 Durable Local Task Store

## Scope

`core/task_store.py` provides a backend-neutral `TaskStore` protocol and a
stdlib `SQLiteTaskStore`. It stores local task contracts, accepted lifecycle
history, execution/step outcomes, checkpoint metadata, artifact manifests and
external-action reconciliation metadata. It does not create workers, resume
incomplete work, transfer ownership, enforce fencing across machines, or run
external actions. Consequential application tool dispatch now runs through
`core.action_gateway.LocalActionExecutionGateway`; the store itself does not
authorize or invoke an action.

The Engine creates a durable task record before starting a planned operation.
Legacy plan steps are currently classified `UNKNOWN`; therefore, if durable
creation fails, the Engine reports that the operation was not started. The
store never turns an executor summary into success. A final task snapshot,
verification result, execution outcome and step records are committed in one
SQLite transaction.

## Location and schema

The lazy default is `%LOCALAPPDATA%\Jarvis MK37\tasks.sqlite3` on Windows and
`$XDG_DATA_HOME/jarvis-mk37/tasks.sqlite3` (or
`~/.local/share/jarvis-mk37/tasks.sqlite3`) elsewhere. The Windows default
rejects a UNC local-app-data path. The database must remain on local storage;
SQLite WAL is not a cloud or network-share persistence mechanism. Importing the
module does not create the directory or database.

Schema version 3 uses `PRAGMA user_version` and transactionally creates:

- `tasks`, with validated TaskRecord JSON plus indexed lifecycle, ownership,
  version, progress, cancellation, verification and tracking columns.
- `task_relations` and `task_steps`, with foreign keys for parent/child,
  dependency and declared-step references.
- `execution_attempts` and `step_records`, with typed status, timestamps,
  attempt counts, verification and allow-listed failure categories.
- `checkpoints` and `checkpoint_artifacts`, storing checkpoint metadata and
  references only.
- `artifact_manifests`, storing opaque metadata and references only.
- `external_actions`, storing action/execution identifiers, idempotency,
  trusted classification, request digest, authorization decision, optional
  approval reference, result reference, lifecycle status, timestamps, and
  explicit reconciliation outcome/evidence reference only.
- `approvals`, storing exact task/step/execution/action scope, request and target
  digests, policy/session references, decision lifecycle and timestamps only.

Schema version 0 is the supported initial migration. Schema version 1 is
migrated in place to add action execution and reconciliation metadata; existing
action rows are retained and receive `UNKNOWN` authorization metadata because
their original authorization evidence was not recorded. A future schema
version is rejected. Existing unversioned databases containing application
tables, missing required columns, or failing SQLite integrity checks are not
rewritten or discarded. Version 2 migrates in place to add approval audit rows
without modifying existing task or action records.

## Transaction and recovery behaviour

Writes use short-lived connections, foreign keys, WAL, `synchronous=FULL`,
`BEGIN IMMEDIATE`, a bounded five-second SQLite busy timeout, and rollback on
failure. Lifecycle updates use compare-and-swap on the expected task version.
Task creation is idempotent only when the same task ID has identical
serialized content; a conflicting duplicate is rejected. Parent creation and
child linkage are committed together. Final execution persistence includes the
adapter-approved lifecycle transitions and outcome in a single transaction.

`list_incomplete_tasks()` and `get_latest_checkpoint()` return validated domain
objects. They are inspection APIs only. Startup does not resume a task. A
caller must inspect ownership and fencing metadata, checkpoint compatibility,
artifact readiness and unresolved external actions before any future recovery
policy considers work.

Per-step execution times are derived from each typed duration and the enclosing
execution timestamps because the current executor outcome does not expose
wall-clock start/end timestamps for each step. They are approximate. The store
does not persist `ExecutionOutcome.summary`, raw exceptions, prompts, user
content, tool parameters or tool results; arbitrary failure codes are reduced
to allow-listed categories.

## Security, retention and limitations

The file inherits the operating system's application-data directory security
boundary. No additional ACL changes or encryption are applied. The database is
not encrypted. Fencing tokens are checked against current local task metadata,
but are not distributed fencing enforcement. Artifact bytes stay
outside SQLite and are not copied. Storage references must be opaque and must
not be local filesystem paths. There is no automatic retention purge or
deletion workflow in this unit; database growth and deletion remain an
operator/application policy decision. SQLite backups, WAL files and filesystem
recovery are outside this unit.

The database is local to one application installation/account and is not
available independently of the laptop. This unit does not provide cloud
durability, multi-process ownership transfer, automatic task resume, or safe
re-execution after process termination. An incomplete task must be reconciled
before further execution.
