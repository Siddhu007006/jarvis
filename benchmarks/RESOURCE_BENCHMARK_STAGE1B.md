# MK37 Stage 1B — Real Workload Benchmark Execution

**Status: PARTIALLY COMPLETE.** Three real Jarvis-stopped runs were captured. Jarvis idle and all six Jarvis-running workload scenarios were blocked because startup can admit a local STT model under the observed memory pressure. No Jarvis workload measurements were collected; no optimization is claimed.

## Conditions and commands

The protocol in `docs/RESOURCE_MEASUREMENT_PROTOCOL.md` specifies three 60-second stopped runs and a 15-minute idle run, with a one-second sample interval. The existing CLI requires no PID for `jarvis_stopped`; every other scenario requires `--pid`. It never launches Jarvis or a model. The three stopped runs used the protocol command shape:

```powershell
python -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stopped_run_1.jsonl
python -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stopped_run_2.jsonl
python -B -m benchmarks.resource_benchmark --scenario jarvis_stopped --duration 60 --interval 1 --output benchmarks/results/stopped_run_3.jsonl
```

All runs completed on 27 November 2026, approximately 23:23–23:27 IST (timestamps are retained as UTC in each raw file). Each produced 60 `resource_sample` records at a requested one-second interval. Normal desktop applications were left running; no application was closed or altered. Jarvis and Ollama process-name checks returned no matching processes before the measurements. The harness ran without a Jarvis PID, as required for this scenario.

## Stopped-baseline results

Statistics below combine 180 samples from three sequential runs. CPU's first sample per run is null because of psutil priming; its result therefore has 177 valid samples. Available RAM and commit are system-wide values, not Jarvis attribution.

| Metric | Median | P05 | P95 | Min | Max |
|---|---:|---:|---:|---:|---:|
| Available physical RAM | 1.649 GiB | 1.112 GiB | 1.792 GiB | 1.005 GiB | 1.869 GiB |
| System commit charge | 26.461 GiB | 26.278 GiB | 27.019 GiB | 26.195 GiB | 28.306 GiB |
| System commit limit | 30.853 GiB | 30.853 GiB | 30.853 GiB | 30.853 GiB | 30.853 GiB |
| Commit charge / limit | 85.763% | 85.171% | 87.574% | 84.901% | 91.745% |
| Total system CPU | 29.4% | 12.0% | 55.2% | 7.9% | 70.4% |
| Actual sampling interval | 1.000 s | 1.000 s | 1.015 s | 1.000 s | 1.016 s |

Jarvis-attributed process count was zero in all 180 samples, as expected for the stopped scenario. Windows `GetPerformanceInfo` supplied commit charge and limit. PDH paging counters were unavailable in all samples (`pages_per_second` and `page_reads_per_second` are null); pagefile usage was unavailable as well. Do not interpret null paging counters as zero paging.

The earlier reported sample of 0.78 GiB available / 89.5% commit was a separate historical observation. This new repeated baseline shows fluctuating but still constrained headroom; it is not directly comparable as a before/after optimization result.

## Scenario status

| Requested scenario | Status | Evidence / blocker |
|---|---|---|
| Jarvis stopped | **MEASURED** — 3 runs, 180 samples | Raw JSONL files listed above. |
| Jarvis running idle | **BLOCKED** | `main.py` starts the engine; `core/engine.py` immediately starts a background STT preload attempt. ResourceManager only rejects heavy work at HIGH/CRITICAL pressure. The observed baseline ranges around 1.5 GiB and often rises above its 1.5 GiB HIGH threshold, where preload can be admitted. With commit at 85.8% median and available memory as low as 1.005 GiB, starting Jarvis risks loading faster-whisper and exhausting headroom. Jarvis was not started. |
| Wake-word active | **BLOCKED** | Requires starting Jarvis and microphone capture; same startup/STT risk. No microphone or worker behavior was exercised. |
| One voice interaction | **BLOCKED** | Requires Jarvis and may load local faster-whisper/TTS. No model was loaded and no interaction was attempted. |
| Screen observation and vision | **BLOCKED** | Requires Jarvis. The prior runtime report found Ollama unavailable; this run did not start it or request a model load. No screenshot inference was attempted. |
| Computer automation | **BLOCKED** | Requires Jarvis and an actual user-approved desktop action. No automation was executed. |
| Combined Jarvis workload | **BLOCKED** | Requires the preceding Jarvis services/tasks; unsafe to attempt without a safer startup/resource assessment. |

No blocked scenario is counted as a successful benchmark. Consequently, idle overhead, wake-word cost, voice peak/retained cost, vision requirements, automation overhead, combined behavior, post-task recovery, and Jarvis worker/process accumulation remain **unmeasured**. No per-service attribution is available from process-level telemetry.

## Safety and interpretation

The decision not to start Jarvis is based on source inspection plus measured system headroom, not a claim that Jarvis would necessarily fail. `ResourceManager` admits heavy work in MODERATE pressure; it does not guarantee a sufficient STT memory margin. Do not change provider/model settings or disable capabilities solely to obtain a benchmark. Reassess after a deliberate, user-approved startup plan that prevents unbounded local-model admission without removing voice capability, and verify Ollama/model availability separately before planning vision measurements.

The baseline records current normal desktop activity, which varied materially (system CPU ranged 7.9–70.4%). Existing application workloads were not frozen or closed, so this spread is part of the observed workstation condition. The system samples are not Jarvis measurements. Paging-rate, GPU/VRAM, audio-buffer, screen-frame, service-health, and task-lifecycle metrics were not available from this external CLI run.

## Next architecture work

Base the next implementation on the demonstrated gap: Jarvis startup may initiate a heavy local STT preload at MODERATE pressure while the machine has limited commit headroom. The next architectural unit should be a **central, observable local-model admission contract** shared by STT and vision, with an explicit reservation/decision result and no preload unless the admitted workload has a defined safety margin. First add controlled tests for NORMAL/MODERATE/HIGH/CRITICAL boundaries and model-owner contention. Before integrating it into startup, define a no-model idle startup path that retains wake-word and voice capability while making STT truly task-scoped; do not solve this by disabling voice. Then repeat Jarvis idle measurement before wake-word or interactive workloads.

