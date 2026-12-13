# Procedural foot placement in Jarvis

Launch from the repository and leave the normal desktop workload running.

```powershell
& .\.venv\Scripts\python.exe -B .\main.py --desktop-mvp --avatar --avatar-lightweight
```

Once the renderer is live, select **Viewing angle → Right three-quarter**. From chat, ask for **Take a step forward 6 cm**, then **Take a step backward 6 cm**. Try **Step right 2 cm** and say **Stop moving** during the step. The request should settle with both feet down. **Where is Black Prince?** reports movement progress and whether a renderer close interrupted it. Hiding or suspending an active move discards that preview pose. A restored renderer starts from rest.

The local interface supports 1–6 cm forward or backward and 1–2 cm sideways within the available preview workspace. The planner takes a reusable two-dimensional travel objective, chooses the support foot, and checks reach and ground registration before the swing. It then moves the other foot and settles the pelvis through the same UES planner, publisher and renderer used for standing. It uses anchored skeletal transforms, a pelvis projection corridor and an analytic leg solve. The floor is relative to the source stance and the shoe orientations remain fixed. Stepping does not move the desktop window or camera.

## Native evidence

- At 1,071 MiB available RAM and 1,750 MiB commit headroom, ResourceManager declined a cold start before any renderer load attempt. [Denied run](verification/foot-placement-v1/runtime.json)
- The next cold start was admitted at **1,609 MiB available RAM and 2,341 MiB commit headroom**. The renderer went to HIGH during startup and remained live. The Qt D3D11 run used the RTX 3050. It passed 11 integration checks and verified startup lease release and renderer/RuntimeManager cleanup. [Native runtime record](verification/foot-placement-v2/runtime.json)
- From a fixed three-quarter camera, the two shoes lifted approximately 16 mm in sequence. Rendered forward displacement was 59.89 and 59.91 mm; the return reached 60.00 mm in the opposite direction. The two short movements took roughly 7.5 and 6.9 seconds. The captured motion is visible but subtle at desktop scale. [Initial](verification/foot-placement-v2/step-0-start.png) · [First lift](verification/foot-placement-v2/step-0-left-lift.png) · [Second lift](verification/foot-placement-v2/step-0-right-lift.png) · [Landed](verification/foot-placement-v2/step-0-landed.png)
- That run recorded a median 124.99 ms swap interval and P95 138.35 ms under HIGH. The active sample showed 277.9 MiB working set, 381.1 MiB private bytes, 29% of one CPU core, 90.15 MiB RTX local graphics memory and 5.30 MiB RTX non-local. The process fell to 172.5 MiB working set and 251.6 MiB private bytes at teardown. GPU engine utilization was unavailable. A single run with other applications active cannot establish a minimum operating threshold.
- A separate run stayed MODERATE and passed all 14 checks for standing, stepping, visible expressions, local chat and cleanup in the same application session. Standing ankle drift was at most 1.60 mm. The step depth remained within 2 mm of the requests, with 2.56 mm sampled lateral deviation on the return. Median swap interval was 48.86 ms. [Combined standing and stepping run](verification/foot-placement-v3/runtime.json)

The desktop now stages and hashes the unchanged 8,920,380-byte VRM in bounded chunks. It validates the mapped staging copy and hands the same file to Qt. A three-run local allocation check using Python `tracemalloc` measured about 24.01 MiB peak for the previous loader and 1.87 MiB for the new staging path. This measures traced Python allocations in the loader. The native observations above do not attribute process memory or GPU changes to the loader. The admission gates and rendering quality policy are unchanged. [Raw allocation measurements](verification/foot-placement-v2/loader-allocations.json)

For a repeatable integrated native capture, choose a fresh output directory.

```powershell
& .\.venv\Scripts\python.exe -B -m benchmarks.black_prince_live BlackPrince/runtime/verification/foot-placement-review --adapter 1 --seconds 12 --step-review --compact-start
```

## Scope and review

Owner visual review is pending. The current controls are short kinematic placements with sampled geometric support, no center-of-mass or force model, floor sensing, shoe-roll, or evaluated skin and clothing collision qualification. They do not establish natural continuous gait, pivot steps, seated support or reach. The stop-at-touchdown case and the interruption announcement have focused automated coverage. The native capture above exercises forward and backward completion.

The authored Master, Movement Lab, previous VRMs and prior evidence were retained. The staged [UES-2.12 knee Lab](../staging/UES-2.12/OWNER_REVIEW.md) is still available. Rollback can reverse this unit's application, loader and benchmark changes while retaining the earlier standing controller and evidence. It needs no character asset or data migration.

Verification passed 400 repository tests, 121 portable Black Prince tests, 708 Python compile checks, the dependency and Git whitespace checks, and 1,599 distinct protected paths from the existing baseline manifests. The original index and HEAD were preserved.
