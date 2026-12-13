# Black Prince sustained render profile

The Windows benchmark ran the actual opt-in Jarvis desktop application with the compact Black Prince VRM, Direct3D 11, synthetic presence and speech-level cues, and a real local battery request. It requested 45 seconds of observation and sampled process and graphics memory approximately every five seconds. It used a temporary task store. [Raw time series](verification/sustained-45s-v1/runtime.json) · [Rest frame](verification/sustained-45s-v1/rest.png) · [Speaking frame](verification/sustained-45s-v1/speaking.png)

```powershell
& .\.venv\Scripts\python.exe -B -m benchmarks.black_prince_live BlackPrince/runtime/verification/sustained-45s-v1 --seconds 45
```

Use a new evidence directory for a repeat. The path above already holds the captured run.

| Measurement | Observed result |
| --- | --- |
| Admission | MODERATE, with 1,798 MiB physical RAM and 3,129 MiB of commit headroom |
| Pressure change | HIGH at about 1,329 MiB physical RAM and 2,140 MiB of commit headroom. Configured timer changed from 66 to 125 ms, hair updates paused, and 3D stayed visible. |
| Startup | First observed swap at 4.995 s, pose binding observed at 5.051 s |
| Frame swaps | Median 118.10 ms and P95 138.39 ms across 374 intervals spanning both tiers |
| Pose callbacks | Median spacing 121.21 ms and P95 130.63 ms across 401 intervals. Median execution 7.02 ms and P95 15.63 ms across 432 callbacks. |
| Jarvis CPU | Warm MODERATE samples ranged from 31.2% to 43.9% of one logical core. Steady HIGH samples ranged from 17.0% to 22.8%. |
| Jarvis working set | 59.9 MiB before startup, 410.7–427.4 MiB while rendering and 288.4 MiB immediately after shutdown |
| Jarvis private bytes | 28.9 MiB before startup, 765.8–771.1 MiB while rendering and 627.2 MiB immediately after shutdown |
| Jarvis process and thread count | One process throughout. Six threads before startup, 43–44 while rendering and 26 immediately after shutdown. |
| DXGI process usage | AMD Radeon 740M local segment approximately 139–140 MiB while rendering. Local usage returned to zero after shutdown. AMD non-local usage and NVIDIA adapter usage both read zero during the run. |

DXGI reports the calling process’s usage against a graphics adapter’s memory budget. The Radeon 740M is integrated, so its local graphics memory can share system RAM. These figures cannot be added to the process working set to estimate total RAM. The Windows GPU Engine counter could not be attached in this session (`0xC0000BC8`). NVIDIA’s utilization sample does not measure the Radeon’s busy time. [Microsoft DXGI memory metric](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgiadapter3-queryvideomemoryinfo)

The pose callback completed well within the observed swap interval. The configured timer changed with pressure, so cadence and load varied together. This run does not quantify time spent waiting on Qt, the GPU, or desktop composition. It also leaves startup cost unattributed between application initialization, asset loading, and the first graphics submission. Graphics usage returned to zero, but process memory remained above the cold sample after Qt closed. Repeated warm show/hide cycles against a matched chat-only run would establish whether that memory stabilizes or accumulates. Resource policy was held constant.

## Matched adapter runs and compact startup

Two separate 22-second Windows sessions used the same compact VRM, transparent view, reduced-resolution MODERATE tier, motor inputs, Qt timing and local battery request. Qt normally uses the system-selected adapter. Its process-local D3D adapter index selected the comparison adapter without changing Windows graphics preferences. The requested adapter accounted for the largest increase in DXGI allocations in each trial. [Qt adapter selection](https://doc.qt.io/qt-6/qtquick-visualcanvas-scenegraph-renderer.html) · [Radeon evidence](verification/dxgi-lightweight-v2-amd/runtime.json) · [RTX evidence](verification/dxgi-lightweight-v2-rtx/runtime.json)

| Metric | Radeon 740M | RTX 3050 Laptop GPU |
| --- | ---: | ---: |
| Physical RAM / commit headroom at admission | 2,026 / 1,983 MiB | 2,081 / 1,986 MiB |
| Physical RAM / commit headroom at active sample | 1,809 / 1,724 MiB | 2,053 / 1,781 MiB |
| First swap / observed rig binding | 2,799 / 3,090 ms | 2,833 / 3,089 ms |
| Frame swap median / P95 | 76.86 / 89.62 ms | 78.27 / 86.62 ms |
| Qt completed GPU frame median / P95 | 1.29 / 1.57 ms | 2.76 / 2.84 ms |
| Jarvis active / after-close working set | 407.5 / 290.8 MiB | 269.0 / 175.2 MiB |
| Jarvis active / after-close private bytes | 405.5 / 279.2 MiB | 361.1 / 237.3 MiB |
| Jarvis active CPU, percent of one logical core | 29.6% | 26.8% |
| Jarvis threads at active sample | 32 | 76 |
| Process-local adapter segment usage | 140.64 MiB Radeon local, which can share system RAM | 73.05 MiB RTX local and 5.44 MiB RTX non-local, plus 8.40 MiB Radeon local |

The two HIGH steady runs used the same 125 ms timer. Their median swaps were 125.19 ms on Radeon and 125.96 ms on RTX. Captured GPU durations had medians of 1.47 ms and 2.67 ms. CPU pose and presence work including publication took roughly 5–6 ms median in HIGH. At MODERATE the Radeon run spent about 11 ms on the pose callback, including a 6 ms median hair step. The earlier 118 ms mixed-tier figure mostly represents scheduled animation updates. A faster GPU alone is unlikely to improve that cadence. Qt GPU duration is asynchronous frame work, so it cannot be added directly to CPU timing or reported as adapter utilization. [Qt render stats](https://doc.qt.io/qt-6/qml-qtquick3d-renderstats.html) · [HIGH Radeon evidence](verification/dxgi-paired-v2-amd/runtime.json) · [HIGH RTX evidence](verification/dxgi-paired-v2-rtx/runtime.json)

The isolated OpenBLAS experiment ran the same 70 UES updates twice. Process private bytes at the end were 379.6 and 26.5 MiB, with 15 and 4 process threads. Both runs produced the same serialized pose and expression SHA-256. The desktop avatar path sets a one-thread default before NumPy initialization while preserving an explicit environment override. Reduced resolution is applied before the first Qt scene load, and the verified VRM payload is released from Python memory once staged for Qt. Earlier comparison harness runs imported NumPy through a startup mock before the thread setting. Those runs are preserved and the engine mock is now installed only when the battery request is made. [OpenBLAS startup configuration](https://www.openmathlib.org/OpenBLAS/docs/runtime_variables/)

The opt-in compact startup requests a ResourceManager lease on the same slot that excludes local heavy operations. A first HIGH sample with enough headroom starts a second-check wait. The preview keeps the startup lease until Qt binds the rig, then operates against resident safety checks. Cancelled or failed loads release the lease when their view is destroyed. The default preview and model admission rules use their existing policy.

The experimental profile uses the existing critical reserve of 768 MiB for physical and commit headroom. It adds a 576 MiB physical startup envelope, a 640 MiB commit envelope and 128 MiB extra headroom to each. The envelopes round up the largest observed compact-run startup working set of 388.2 MiB or private bytes of 449.6 MiB plus the largest observed graphics allocation of about 141 MiB. The envelopes conservatively allow for overlap across accounting categories. The extra headroom is a guard between samples and the trial does not establish a production minimum. Unknown commit and CRITICAL pressure deny compact startup. Under HIGH the loader creates the reduced target before the scene is shown and hair simulation pauses while core motor, face and conversation continue.

The actual opt-in lease run started the RTX at 2,212 MiB physical headroom and 2,071 MiB commit headroom, both MODERATE. The lease was active during view creation and released by shutdown. All checks passed. Available RAM reached 1,815 MiB and commit headroom reached 1,519 MiB in the sustained series. The lowest observed earlier desktop cold witness was 1,592 MiB physical RAM and 1,122 MiB commit headroom under the legacy MODERATE rule. Its instrumented startup had an already-imported thread pool. The lowest sampled active headroom in the earlier HIGH trials was 1,051 MiB on the RTX. These are observations from different trials. Neither establishes minimum requirements. An earlier HIGH attempt at 1,111 MiB was denied. Naturally sampled headroom later stayed above the constrained band, so successful cold start while physically below the HIGH entry boundary is pending. [Compact lease run](verification/compact-admission-v2-rtx/runtime.json) · [Legacy cold witness](verification/dxgi-lightweight-v1-amd/runtime.json) · [Denied attempt](verification/dxgi-paired-v1-amd/runtime.json)

Start the compact desktop preview from the repository. The renderer still requires measured physical and commit headroom on each launch.

```powershell
& .\.venv\Scripts\python.exe -B .\main.py --desktop-mvp --avatar --avatar-lightweight
```

The bounded adapter command below selects the measured RTX index on this machine. Use `--adapter 0` for Radeon and choose a new evidence directory for each run. This is a native benchmark with synthetic presence cues and a local battery read. It saves images of the companion window only.

```powershell
& .\.venv\Scripts\python.exe -B -m benchmarks.black_prince_live ("BlackPrince/runtime/verification/owner-rtx-" + (Get-Date -Format yyyyMMdd-HHmmss)) --adapter 1 --seconds 22 --compact-start
```
