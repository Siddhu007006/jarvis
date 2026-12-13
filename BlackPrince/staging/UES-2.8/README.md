# UES-2.8 Hair and Scalp Dynamics

## Source audit

Blender reopened the hash-pinned master independently. The hair surface has 3,423 vertices in 50 connected components. It contains a skull-weighted cap and multiple overlapping sections. Nine frontal or lateral pivots, ten rear pivots and two low side pivots have hair weights. The pivots are direct children of the head or its rigid hair root. Each weighted section has a single pivot. The lab samples the outer weighted geometry to calibrate each spring lever and uses the existing skinning to move the section from its fixed attachment toward the tip.

The two ribbon bones carry vertices in the clothing mesh. They use shorter angular travel and higher spring stiffness and damping than the long locks. The headband follows the head. Chest ribbons, other clothing and metal remain in their existing paths. The source registers VRM metadata types but contains zero VRM 1.0 springs, colliders and collider groups and zero VRM 0.x bone and collider groups. The Master’s T-Pose action has channels for the hair and ribbon bones. R6 and BP8 playback keep their original ownership and bindings. [Native inventory](verification/source.json)

## Motion and collision

The portable solver uses each weighted section as one constrained spring endpoint. Restoring acceleration, fixed-length projection and an angle cone keep the endpoint within the rig’s usable range. A 10 ms integration step accepts moving inputs from the committed UES body, with interpolation between samples, capped velocity and a reset after a timing or position discontinuity. Damped velocity produces lag, turn reversal and settling. A bind-relative gravity bias preserves the existing hairstyle in neutral at defaults. Head movement changes the relative gravity and inertia, and explicit directional force and airflow can act while the body is stationary. Group selection isolates bangs, side locks, rear hair or ribbons and the renderer receives the combined pose via the existing native adapter.

Compared with Blender baking and strand simulation, a single endpoint per weighted pivot fits this source, runs incrementally and keeps the established topology. VRM spring bones are a compatible reference for the constraint and attachment model. This stage uses the project’s own UES timing and follows the supplied source pivots. Export and desktop integration remain separate. [VRM spring bone specification](https://github.com/vrm-c/vrm-specification/blob/master/specification/VRMC_springBone-1.0/README.md) · [Position Based Dynamics](https://matthias-research.github.io/pages/publications/posBasedDyn.pdf)

Proxy capsules follow the scalp, face, cheeks, ears, neck, upper chest, shoulders and upper arms. Each lever has a tip and an intermediate witness, with allowances for their existing spacing in bind. Neighbor projections use limited tip spacing. Capsule intersections and residuals remain visible in the diagnostics, and evaluated hair/body and hair/clothing triangle intersections are counted separately. This stage provides sampled proxy response. Continuous mesh contact, distributed self-collision, multi-link hair dynamics and strand-level physical fidelity remain unqualified.

A first stress pass exposed excessive separation between short, overlapping frontal sections. The stage tightens the angular caps and adds greater stiffness to shorter pivots. The side and rear renders show visible secondary motion while the hair cap and default hairstyle hold their source geometry. The cheek and mid-lock revision reduced the stationary airflow case’s peak-frame hair/body overlap candidates from 247 to 169. The rigid comparison had 24. The repeated reversal also produced more candidates after the revision. Its selected peak frame may differ between solver versions. Collar and face intersections remain open for integrated review. [Endpoint-only comparison](verification/endpoint-only.json) · [Current collision evidence](verification/dynamics.json)

## Verification and handoff

- The native headless check compares actual weighted mesh against the rigid version of the same committed body pose. It checks every hair anchor and output lever length, scalp vertices with no spring influence, exact neutral, unchanged body mesh during the comparison and separate ribbon motion. The speed control test uses identical head objectives with two execution speeds and disables contact projections to isolate inertia.
- At the same turn target, the rapid run peaked at 18.99 mm of endpoint deflection. The slow run peaked at 7.14 mm. After the body stopped, those offsets were 6.47 mm and 0.21 mm respectively. The final reset reproduced the evaluated neutral mesh exactly. Across the physics comparisons, all 1,575 scalp-only vertices stayed fixed relative to the head.
- Over 1,297 headless native updates, median motor, hair and mesh update time was 9.30 ms and P95 was 16.47 ms. The 1,600-update portable pass measured 3.23 ms median and 5.16 ms P95. A five-second paced 30 Hz portable pass recorded zero overruns and 11.9% CPU expressed as a share of one logical core. The containing Blender process held about 796 MiB working set and 1,072 MiB private bytes at the start and end of that short pass. These are process-wide measurements after loading and rendering the character. Desktop GPU use and long-duration deployment remain unmeasured.
- The viewport check reopens the pinned Lab independently. It runs every guide, exercises live retargeting and cancellation, freezes the mesh while paused, compares physics on and off at the same body pose, toggles the proxy drawing and verifies immediate trace-linked persistence and cleanup. Automated verdicts remain under verification/native_owner. The owner review directory is separate.
- The final run passed 51 native viewport checks, all eight guides and 114 Black Prince tests, including seven focused hair tests. Syntax compilation covered 279 Python files. The independent replay matched all 337 R6 frames and exercised 294 BP8 clips across 11,593 frames. The preservation check matched 1,411 protected paths, five exact before-state copies and the starting Git status.
- [Evaluated geometry, collider and performance evidence](verification/dynamics.json)
- [Front, side, rear and three-quarter render pairs](verification/renders)
- [Native Blender interaction checks](verification/native.json)
- [337-frame R6 and BP8 playback](verification/blender_regression.json)
- [Owner verification checklist and launch command](OWNER_REVIEW.md)
- [Preservation and exact file inventory](verification/delivery.json)

The published review takes an independently reopened disposable copy of the pinned lab. To return to the preceding stage, use the UES-2.7 launcher. Use the exact before-state copies to compare or revert the three governance changes if needed. The Master and active Movement Lab require no asset rollback.

## Reproduce the checks

```powershell
$b = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$p = 'C:/Program Files/Python312/python.exe'
$env:OPENBLAS_NUM_THREADS = '1'
& ./.venv/Scripts/python.exe -B -m unittest discover -s BlackPrince/hair28/tests -v
& ./.venv/Scripts/python.exe -B -m pip check
git diff --check
& $b -b BlackPrince/BlackPrince_Master.blend --disable-autoexec -t 3 --python-exit-code 19 --python BlackPrince/hair28/audit.py
& $b -b BlackPrince/BlackPrince_Master.blend --disable-autoexec -t 3 --python-exit-code 19 --python BlackPrince/hair28/replay.py
& $b -b BlackPrince/BlackPrince_Master.blend --disable-autoexec -t 3 --python-exit-code 19 --python BlackPrince/hair28/verify.py
& $p -B -m BlackPrince.hair28.publication publish
& $p -B -m BlackPrince.hair28.publication open --smoke
```
