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

