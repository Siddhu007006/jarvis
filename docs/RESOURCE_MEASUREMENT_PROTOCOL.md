# Jarvis MK37 Resource Measurement Protocol

## Purpose and scope

This Stage 1 protocol establishes repeatable observations. It does not tune scheduling, change service lifecycles, start local models, or establish that Jarvis resource usage has improved. The architecture reference is `MK37_SYSTEM_ARCHITECTURE_RESOURCE_PLAN.md`, especially Sections 5, 7, 14, and 16. The current checkout's latest architecture validation evidence is summarized in `docs/ARCHITECTURE.md` and `docs/TEST_RESULTS.md`; historical values in those reports are not current measurements.

The opt-in collector is `core/telemetry.py`; the independent CLI is `benchmarks/resource_benchmark.py`. The collector creates no worker thread, queue, model client, or application service. It writes JSONL synchronously at the requested interval. Existing ResourceManager sampling is intentionally not called: its `sample()` mutates pressure/hysteresis state and could therefore change admission decisions. If supplied in-process, ResourceManager telemetry uses its read-only `telemetry_snapshot()` and the collector adds current OS memory/commit headroom. Samples are schema version 2; historical version 1 rows remain valid.

## Command

From the repository root:

```powershell
python -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stopped.jsonl
python -m benchmarks.resource_benchmark --scenario jarvis_idle --pid 1234 --duration 900 --interval 1 --output benchmarks/results/idle.jsonl
```

Jarvis is never started by this command. For non-baseline scenarios, start Jarvis through its normal user flow in a separate terminal and provide its root PID. Preserve the user's normal, changing application workload. After the recorder announces the start, manually exercise the scenario; the harness does not synthesize voice, screenshot, vision, or automation work. Do not launch Ollama or load a model for a run unless that is an explicitly planned real workload and independently approved. A diagnostic run must not close or modify unrelated applications.

Use the following scenario names consistently:

| Scenario | Required condition during the sample window |
|---|---|
| `jarvis_stopped` | Confirm Jarvis is stopped; no `--pid`. This establishes the workstation baseline under the applications currently in use. |
| `jarvis_idle` | Jarvis running, no task initiated. |
| `wake_word_active` | Jarvis running with the wake-word listener active and no interaction. |
| `voice_interaction` | Exercise one voice request and retain samples before, during, and after it. |
| `screen_and_vision` | Exercise screen observation and one user-requested vision task. The harness itself makes no screenshot or model request. |
| `computer_automation` | Exercise one representative user-approved automation task. |
| `combined_workload` | Exercise the representative combination defined for the run; note the exact sequence outside the telemetry file if a human run log is needed. |

Compare runs only when the duration, interval, scenario, Jarvis version, and normal application conditions are reasonably comparable. Run each condition more than once; the initial system baseline should follow the architecture plan's repeated-sample protocol (three 60-second runs), while idle and active states should use longer windows as specified there. Do not require a fixed list of applications to be open.

## Captured data

- Physical RAM total, available, and used percentage come from `psutil.virtual_memory()`.
- Windows system commit charge and limit come from `GetPerformanceInfo` commit page counts multiplied by the reported page size. Paging rates (`Memory\Pages/sec` and `Memory\Page Reads/sec`) come from Windows PDH English counters. A counter that cannot be sampled is `null`; do not substitute pagefile usage for system commit. `pagefile` reports psutil's pagefile/swap values separately where available.
- Total CPU is psutil's system-wide CPU percentage. Its first reading is `null` because `psutil.cpu_percent(interval=None)` needs a priming interval.
- For an explicitly supplied Jarvis PID, the process tree is sampled recursively. Each process reports working set (`rss`) and private bytes separately, cumulative CPU time, per-process CPU, parent PID, and thread count. Process CPU percentage is `null` on that process's first sample. The one-core percentage can exceed 100; the system-capacity percentage divides it by logical CPU count.
- Process-tree memory is a sum of process working sets/private bytes. Shared pages can be counted more than once. It is not a measurement of unique physical pages attributable to Jarvis. Only descendants visible through the OS process tree are included.
- RuntimeManager and EventBus health can be passed directly to `ResourceTelemetry` in-process. The separate PID-based CLI reports OS process/thread counts but cannot introspect Python service health in another process; no IPC or service migration is added in this stage.
- ResourceManager can also be supplied in-process. The collector reads its public `telemetry_snapshot()` only; it does not call `sample()` or alter pressure/admission state. ResourceManager records include pressure, active leases, profile characterization, decision counts and known rejection categories, but omit task identifiers and arbitrary text.
- Task lifecycle metadata can be appended with `TelemetryRecorder.record_task`. The recorder allow-lists metadata fields and ignores payload/prompt/image/audio keys. IDs must be opaque, not user content. Queue, task start/end, model timing, route, resource admission/lease, cancellation, retry and result fields are available to callers, but this stage does not instrument every existing service call site.
- Optional resource-retention counters can be supplied as numeric values (for example, an audio buffer size, frame count, cache size, or queue depth), and a model-name-to-loaded boolean map can report known local model residency. This stage does not infer audio buffer, screenshot, cache, or model residency from process memory. The standalone CLI cannot read these in-process values from another PID.

Each sample includes an ISO-8601 UTC timestamp and elapsed sampling interval. Benchmark run records include a run ID, scenario, UTC start/end, git revision, dirty-worktree boolean, root PID, interval, and optional opaque workload label. No changed filenames are recorded. The output schema is `benchmarks/resource_telemetry.schema.json` and accepts historical schema v1 records. Unavailable/unprimed metrics are null, not zero. The collector streams one record at a time and retains no sample history in memory.

## Output example

Illustrative schema example (numbers are fabricated to show field meanings, not a machine measurement):

```json
{"schema_version":1,"record_type":"resource_sample","run_id":"opaque-run-id","scenario":"jarvis_idle","sample_index":1,"timestamp_utc":"2026-11-27T16:00:01+00:00","sampling_interval_seconds":1.0,"system":{"physical_ram_total_bytes":17179869184,"physical_ram_available_bytes":4294967296,"physical_ram_used_percent":75.0,"commit_charge_bytes":21474836480,"commit_limit_bytes":34359738368,"commit_percent":62.5,"pages_per_second":0.2,"page_reads_per_second":0.0,"paging_activity_counters_available":true,"pagefile":{"used_bytes":1073741824,"total_bytes":8589934592,"percent":12.5},"total_cpu_percent":18.4,"cpu_percent_primed":true,"logical_cpu_count":12},"jarvis":{"root_pid":1234,"process_count":2,"thread_count":44,"working_set_bytes":524288000,"private_bytes":419430400,"working_set_aggregation_note":"Working-set sums may double-count shared physical pages.","private_bytes_aggregation_note":"Private bytes are committed private memory, not physical RAM or system commit charge.","cpu_time_user_seconds":42.1,"cpu_time_system_seconds":7.3,"cpu_percent_one_core_sum":3.5,"cpu_percent_system_capacity":0.29,"cpu_percent_valid_process_count":2,"cpu_percent_note":"First sample for each process is omitted; one-core percentage may exceed 100.","processes":[]},"runtime":null,"event_bus":null,"resource_retention":null}
```

The CLI additionally writes `benchmark_run` and `benchmark_end` records. This example is not a baseline, acceptance result, or claim about current memory usage.

## Overhead and interpretation

Use a short standalone collector timing run on the target machine before long captures, then compare collector-on/off CPU over equivalent idle intervals. Sampling is synchronous and polling does not overlap itself; low intervals increase instrumentation overhead. The CLI enforces a 250 ms minimum and defaults to one second. A sample includes a process-tree walk and several OS queries; for low-noise baselines use one-second or slower intervals. Output I/O occurs in the sampling caller and is included in the sample loop's cadence. Do not interpret the requested interval as hard real-time scheduling.

No per-service memory attribution is claimed. Process-level CPU is cumulative/interval-based and includes unrelated work performed by that process. Total system CPU includes all applications. Commit charge is not physical RAM; private bytes are not working set; pagefile occupancy is not commit charge. PDH paging-rate counters can be unavailable due to permissions/platform changes. GPU/VRAM, thermal state, per-thread CPU, audio buffer sizes, screen frame bytes, and durable queue contents are not measured automatically here. Model residency and resource-retention values are caller-supplied, not discovered from a remote Jarvis process.

For reliable comparisons, capture multiple runs, retain the raw JSONL, record software revision and scenario conditions separately, and compare ranges/percentiles. Do not add private-byte totals to available RAM or use process working-set sums as unique system memory. Do not claim optimization from these measurements alone.

## Runtime task correlation

Runtime task telemetry is opt-in. Set `JARVIS_TELEMETRY_PATH` to a JSONL output path before starting Jarvis to record `execution` start/finish records and `execution_step` timing records. Without this variable, the Engine does not write runtime task telemetry. Recording is synchronous, uses no sampler thread or queue, and write failures are isolated from task execution.

Each `agent_task` executor attempt receives a distinct `execution_id`. A successfully constructed task record adds its `task_id`; an untracked attempt retains the `execution_id` and has no `task_id`. Step records contain only opaque step IDs, operation names, status, attempt count, verification result, duration, and safe failure codes. They omit goals, descriptions, parameters, prompts, tool results, screenshots, and audio. These records use schema version 3; earlier benchmark and resource records remain valid as versions 1 and 2.

To relate benchmark samples to task work, compare each sample's `timestamp_utc` with execution start and finish timestamps. This is temporal correlation only. System and process-tree memory/CPU remain shared measurements: overlapping tasks and unrelated work cannot be attributed to an individual task from these samples. Concurrent task intervals must be reported as overlapping context, not per-task resource consumption.

