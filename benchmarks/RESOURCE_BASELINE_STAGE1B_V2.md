# Stage 1B — Application Telemetry and Stopped Baseline

**Status: PARTIALLY COMPLETE.** Synchronous application-state telemetry and a new repeated stopped-Jarvis baseline were verified. These measurements establish observability; they do not demonstrate a resource improvement or characterize Jarvis workloads.

## Implementation

Schema v2 keeps historical v1 JSONL records valid. `ResourceTelemetry` optionally reads RuntimeManager `snapshot()`, EventBus `health()`, and ResourceManager `telemetry_snapshot()` APIs. The ResourceManager method is read-only; telemetry does not invoke its state-mutating `sample()`. Current OS available RAM and commit headroom are included beside that manager's last sampling age. Runtime and EventBus values use field allow-lists, and ResourceManager reasons use known categories. Task IDs, exception text, prompts, audio, images, screenshots, and changed file paths are excluded.

The collector is synchronous and caller-owned. It adds no thread, queue, periodic sampler, model call, or IPC channel. The separate CLI cannot read Python service state from an unrelated Jarvis process; its runtime/event/resource-manager nodes remain null. Process rows identify the supplied root as `jarvis_root` and other descendants as `descendant_unclassified`; OS parentage alone does not prove whether a child is a Jarvis helper or an application opened for the user.

Benchmark run metadata includes schema version, run ID, scenario, start/end timestamps, requested interval and duration, root PID, git revision, dirty-worktree boolean, and optional opaque workload label. The dirty flag is boolean only; no filenames are included.

## Sampling overhead

Using `.venv\Scripts\python.exe`, one warm-up followed by 40 synchronous samples produced:

| Statistic | Updated collector |
|---|---:|
| Mean | 0.703 ms |
| Median | 0.715 ms |
| P95 | 0.954 ms |
| Maximum | 1.257 ms |

The earlier pre-change timing record was mean 0.881 ms, median 0.846 ms, p95 1.175 ms, max 1.308 ms over 40 calls. These are separate short timing captures, not a controlled collector-on/off system CPU comparison. They do not prove lower overhead or lower Jarvis resource use.

## New stopped-Jarvis capture

Before collection, the live check observed 0.857 GiB available RAM, 70.21% commit charge, and no process whose name contained `ollama`. Three runs completed sequentially, each for 60 seconds at a requested one-second interval. No Jarvis PID was supplied and the CLI did not start Jarvis or Ollama. Normal desktop activity continued. No fixed application list was assumed. The raw records report revision `0a50a7190935f73447c1b46bc03173501e92e429` and `git_worktree_dirty: true`.

| Metric | Median | P05 | P95 | Min–max | Valid samples |
|---|---:|---:|---:|---:|---:|
| Available physical RAM | 1.285 GiB | 0.686 GiB | 1.548 GiB | 0.469–1.574 GiB | 180 |
| Commit charge | 21.192 GiB | 20.919 GiB | 22.037 GiB | 20.892–22.054 GiB | 180 |
| Commit / limit | 69.392% | 68.499% | 72.158% | 68.411–72.214% | 180 |
| Total system CPU | 25.6% | 12.7% | 44.9% | 8.7–73.7% | 177 |
| Sampling interval | 1.000 s | 1.000 s | 1.015 s | 1.000–1.016 s | 177 |

Jarvis-attributed process count was zero for all 180 samples. PDH paging counters and pagefile counters were unavailable in all samples (`null`), not zero. System available RAM recovered to 1.214 GiB after the final capture. No before/during/after Jarvis measurements are available because Jarvis was not started. Raw JSONL files:

- `benchmarks/results/stage1b_v2_stopped_1.jsonl`
- `benchmarks/results/stage1b_v2_stopped_2.jsonl`
- `benchmarks/results/stage1b_v2_stopped_3.jsonl`

Commands executed:

```powershell
.\.venv\Scripts\python.exe -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stage1b_v2_stopped_1.jsonl --workload-label stage1b_stopped_baseline
.\.venv\Scripts\python.exe -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stage1b_v2_stopped_2.jsonl --workload-label stage1b_stopped_baseline
.\.venv\Scripts\python.exe -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stage1b_v2_stopped_3.jsonl --workload-label stage1b_stopped_baseline
```

## Verification and limits

- **PROVEN:** ResourceManager snapshot path does not sample or mutate pressure (focused test); lifecycle metadata and EventBus latency metrics are allow-listed; metadata privacy and absent optional-provider behavior pass focused tests.
- **PROVEN:** an integration test started an actual RuntimeManager with a test service and an actual EventBus, sampled both through their public health APIs, and stopped them. ResourceManager sampling was explicitly patched to fail in the companion integration test, proving telemetry uses only its read-only API. This is API integration evidence, not a full Jarvis application run.
- **PROVEN:** the benchmark emitted 180 stopped-system samples with run metadata and null unavailable counters; all samples had zero Jarvis processes.
- **PROVEN:** a controlled Python parent/child harness reported the root PID and child PID/parent relationship with `jarvis_root` and `descendant_unclassified` labels; the owned child was terminated and joined by that harness. This is not a Jarvis workload.
- **UNKNOWN:** real service health in a live Jarvis process, per-service CPU/RAM, task-level attribution, active Jarvis workload resource costs, and whether unavailable PDH paging values correspond to low or high paging.

Available RAM briefly fell to 0.469 GiB during the requested baseline. The measurement did not start expensive work and system available RAM later recovered, but this capture demonstrates that baseline headroom is variable and constrained. No workload scenarios were run.

Repository verification in `.venv` completed with `python -B -m unittest discover -s tests`: **90 passed, 0 failed**. Python AST parsing passed for the four changed Python source/test files. `pip check`, imports of the telemetry/resource/benchmark modules, CLI `--help`, and `git diff --check` passed. JSON Schema Draft 2020-12 validation used the system Python's installed `jsonschema 4.26.0`: schema self-check passed and all 186 records in the three new JSONL files validated (0 invalid). The project `.venv` does not include `jsonschema`; no package was installed.
