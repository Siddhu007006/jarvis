# Resource Baseline — Phase 1

## Method

Measure three 60-second samples per state using Windows performance counters: available physical memory, committed bytes/commit limit, pages/sec, CPU; measure Jarvis and Ollama working set, private bytes, and thread count separately. Record startup/shutdown duration from structured runtime events. Do not use Task Manager working set as the sole memory metric.

States required before performance acceptance: workstation alone, Jarvis idle/listening, active cloud conversation, STT, visual reasoning, automation, and proactive work. The remaining states require the forthcoming lifecycle instrumentation because launching the present stack would auto-load/fail models under existing high pressure.

## Recorded workstation baseline (2026-11-27 20:11 IST)

| Metric | Result |
|---|---:|
| Physical RAM | 15.27 GiB |
| Available RAM | 1.15–1.21 GiB |
| Commit charge | 20.99–21.04 GiB / 30.54 GiB limit |
| CPU | 20.85–28.04% |
| Paging | 17.94–276.94 pages/sec |
| Ollama processes | none |
| Active process mapped to this checkout | none |

This is a **HIGH** memory-pressure baseline by available-memory and commit evidence. It must not be mistaken for a Jarvis measurement. Existing log evidence from an earlier Jarvis run reports 14.2 GB RAM used at ProcessMonitor initialization, a failed Moondream load, and a 92.2% wake-word CPU sample; it is diagnostic evidence, not an acceptance measurement.

## Baseline conclusion

Jarvis must begin in a lightweight mode at this pressure: no speculative local model load; no STT preload until a genuine wake request; bounded observers; and a cloud-first provider route. We will rerun all states after resource lifecycle controls are implemented.

## Stage 1B application telemetry baseline (2026-11-28)

Three sequential stopped-Jarvis runs used the schema-v2 collector at a requested 1-second interval for 60 seconds each, with the normal desktop workload left running. No Jarvis PID was supplied. Ollama was not running. This is a system baseline, not a Jarvis workload measurement.

| Metric | Median | P05 | P95 | Min–max |
|---|---:|---:|---:|---:|
| Available physical RAM | 1.285 GiB | 0.686 GiB | 1.548 GiB | 0.469–1.574 GiB |
| System commit charge | 21.192 GiB | 20.919 GiB | 22.037 GiB | 20.892–22.054 GiB |
| Commit charge / limit | 69.392% | 68.499% | 72.158% | 68.411–72.214% |
| Total system CPU | 25.6% | 12.7% | 44.9% | 8.7–73.7% |

There were 180 samples, with 177 valid CPU and sampling-interval observations after first-sample CPU priming. The median interval was 1.000 seconds and the maximum was 1.016 seconds. Jarvis process count was zero for all samples. Windows PDH page-rate counters and pagefile values were unavailable in all samples (`null`), not zero. During sampling available RAM fell as low as 0.469 GiB and recovered to 1.214 GiB after the run. New raw output: `benchmarks/results/stage1b_v2_stopped_1.jsonl`, `_2.jsonl`, and `_3.jsonl`.

The current git revision recorded in all run metadata is `0a50a7190935f73447c1b46bc03173501e92e429`; the worktree was dirty. See [Stage 1B v2 telemetry report](../benchmarks/RESOURCE_BASELINE_STAGE1B_V2.md). These numbers are not directly comparable to 2026-11-27 measurements as optimization evidence: they reflect a different live desktop interval and expanded run metadata only; the underlying system metrics retain their same definitions.

## Stage 1B repeated Jarvis-stopped baseline (2026-11-27 23:23–23:27 IST)

Three sequential 60-second captures were taken at a requested one-second interval with normal desktop applications left running. No Jarvis PID was supplied and no Jarvis/Ollama process was present by process-name check. Results aggregate 180 system samples; these are workstation measurements, not Jarvis attribution.

| Metric | Median | P05 | P95 | Min–max |
|---|---:|---:|---:|---:|
| Available physical RAM | 1.649 GiB | 1.112 GiB | 1.792 GiB | 1.005–1.869 GiB |
| Commit charge | 26.461 GiB | 26.278 GiB | 27.019 GiB | 26.195–28.306 GiB |
| Commit limit | 30.853 GiB | 30.853 GiB | 30.853 GiB | 30.853 GiB |
| Commit percentage | 85.763% | 85.171% | 87.574% | 84.901–91.745% |
| Total system CPU | 29.4% | 12.0% | 55.2% | 7.9–70.4% |

Raw records: `benchmarks/results/stopped_run_1.jsonl`, `stopped_run_2.jsonl`, and `stopped_run_3.jsonl`. Commit charge/limit were collected with Windows `GetPerformanceInfo`. PDH paging-rate counters were disabled/unavailable, and pagefile usage was unavailable; null values do not mean zero paging. See [Stage 1B benchmark report](../benchmarks/RESOURCE_BENCHMARK_STAGE1B.md) for sampling details and blocked scenarios. Jarvis idle and active workload measurements were not attempted because startup may admit a faster-whisper preload under the measured constrained headroom.

