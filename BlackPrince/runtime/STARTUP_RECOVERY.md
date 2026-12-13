# Black Prince startup and recovery

## Owner startup incident

The available owner excerpt records a fresh ResourceManager transition from NORMAL to HIGH. The terminal launch writes logs to the console. No repository log contained the original startup sample. The exact available RAM, commit charge and subsequent renderer messages for that run are unavailable.

A fresh NORMAL → HIGH classification corresponds to **768 ≤ available RAM < 1,536 MiB**. The previous startup code deferred a cold view before calling `_show_view()` when ResourceManager returned HIGH. It opened chat, kept the request active and polled every 2.5 seconds for recovery. It did not record the exact RAM reading or a separate renderer attempt. This path explains the reported chat-first startup and was reproduced at HIGH in the native application. A Qt load failure has a separate diagnostic and requires a renderer attempt.

ResourceManager classifies physical available memory as CRITICAL below 768 MiB, HIGH from 768 to under 1,536 MiB, MODERATE from 1,536 to under 3,072 MiB, and NORMAL from 3,072 MiB. A latched HIGH tier requires at least 3,532.8 MiB and 60 seconds since its last transition to clear. CRITICAL can clear at 1,766.4 MiB after the same cooldown. The existing ResourceManager policy and local model leases are unchanged.

The renderer gate uses pressure classification. The native profile estimates about **760 MiB of incremental private memory** and **373 MiB of incremental working set** during this measured run. These are sampled process deltas, with no claim of a minimum or transient peak. The packaged VRM is 8.92 MB. The 350 × 513 fallback portrait has a 0.685 MiB decoded RGBA image before Qt’s additional display buffers.

## Desktop behavior

| Resource condition | Result |
| --- | --- |
| NORMAL | Admitted 3D uses a 33 ms update timer and full resolution. |
| MODERATE | Admitted 3D uses a 66 ms update timer and 75% render scale. |
| HIGH, 3D unloaded or still initializing | The live renderer is deferred. The app displays the packaged Black Prince portrait without creating a Quick 3D scene. Clicking the portrait opens chat. |
| HIGH, 3D already loaded | The existing view stays visible at a 125 ms update interval and 55% render scale. Hair physics is paused. |
| CRITICAL | The app releases the 3D view and any portrait. The existing chat remains usable. |

Deferred and suspended states sample every five seconds. Two consecutive eligible samples are required before another 3D load. A new denial resets that count. Initialization and asset errors produce a distinct status and can be retried through **Show or hide companion**. Hiding the companion cancels recovery. A rendering transition preserves the current chat window and transcript.

Startup and transition logs include the observed available RAM, Windows commit headroom when available, load attempts and retry cadence. The desktop intent **Where is Black Prince?** reads the controller’s latest immutable status locally. The answer reports the loaded, deferred, suspended, recovering or unavailable state and whether a portrait is visible. It uses the existing conversation route and requires no filesystem access or provider request.

## Verification on Windows

- Native 3D started at **3,098.4 MiB available RAM and 3,894.5 MiB commit headroom** at NORMAL and moved into MODERATE as the real workload changed. The first observed frame arrived after **2.47 s**. Median and P95 frame intervals were **76.79 and 90.36 ms**. Working set before, while active and after release was **58.41 / 431.27 / 292.88 MiB**. Private memory was **29.80 / 778.84 / 635.31 MiB**. The warm interval used **34% of one logical CPU core**. The renderer skipped **2,630 of 5,478** possible rotation writes and **2,849 of 3,320** possible morph weight writes. [Real desktop run](verification/startup-recovery-real/runtime.json)
- A separate run used the actual Windows app, with HIGH and CRITICAL inputs injected above the real ResourceManager’s safety floor. At cold HIGH, the portrait was visible with zero 3D load attempts and chat remained closed. The local status answer reported the deferral. The first 3D view opened after two safe samples, stayed visible at resident HIGH and released at CRITICAL. It recovered after two new safe samples and kept the same conversation. Two loads occurred across the entire run. [Recovery sequence](verification/startup-recovery-v1/runtime.json) · [Portrait capture](verification/startup-recovery-v1/high-portrait.png)
- The app used Direct3D 11 in both runs. Windows GPU Engine and GPU Process Memory counters returned `0xC0000BB8`. The active NVIDIA snapshot was 10 MiB and 0% at adapter scope. These observations cannot establish Jarvis-specific GPU usage or VRAM.
- The repository passed 383 Jarvis tests, 118 Black Prince portable tests, 356 Python syntax checks, dependency and Git whitespace checks, and verification of all 1,411 protected-file hashes.

## Owner check

```powershell
& .\.venv\Scripts\python.exe -B .\main.py --desktop-mvp --avatar
```

With your usual apps open, check that either 3D or the low-memory portrait appears. Open chat and ask **Where is Black Prince?**. If 3D is deferred, keep Jarvis open. It retries as its ResourceManager admits it. The `Companion phase=` lines in the terminal show the real decision and available memory.
