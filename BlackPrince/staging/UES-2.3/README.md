# UES-2.3 Hand Anatomy Lab

**Staged for owner review.** The bilateral wrist, palm, finger and thumb charts work through the existing UES motor. Thumb opposition and object fitting are experimental. The evaluated skin still shows overlap in some poses. Dynamic grasp, collision and visual anatomy remain unqualified. [UES-2.2 scoped closure](UES-2.2-CLOSURE.md)

## Open the Lab

From the Jarvis repository in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.3\Open-MovementLab.ps1
```

Open **Black Prince → UES-2.3 Hand Anatomy Lab → Open Hand Review**. Select **Left**, **Right**, or **Both** and run a guide. Use **Palm**, **Back of hand**, **Thumb side** or **¾** for close-ups. **Skin** and **Dressed** change visibility. The palm correction switch leaves the bone pose unchanged.

Select a digit and use **Apply Joint Targets** for named axes. **Apply Coordinated Curl** generates a resting or active curl. **Oppose Selected Fingertip** computes a target-specific pose. **Fit Object · Static Only** shows the selected sphere, cylinder or box in a palm-relative frame. Radius and reach alter the fixture. The guides select repeatable targets automatically. **Pause** holds simulated time, **Cancel After Segment** clears pending movements and cancels at the end of the bounded certified chart segment, and **Reset** restores bind. Use **Save Owner Verdict** before changing pose. [Owner checklist](OWNER_REVIEW.md)

## Anatomy and boundaries

- **Wrist and forearm.** The two wrist axes derive from the palm plane and longitudinal hand axis. Flexion/extension and deviation share a combined envelope. UES-2.2 forearm roll supplies the wrist's moving reference frame. A palm orientation target can be fitted within the two wrist axes. Axial orientation requests outside that reach are reported. [ISB coordinate recommendations](https://isbweb.org/images/documents/standards/Wu%20et%20al%20J%20Biomech%2038%20%282005%29%20981%E2%80%93992.pdf) · [Active wrist ranges](https://pubmed.ncbi.nlm.nih.gov/23826904/)
- **Palm.** Native inspection found 16 hand and digit bones per side, no separate non-thumb metacarpals, and 1,279 left and 1,250 right hand-weighted vertices in the inspected regions. Transverse and longitudinal curvature reposition the MCP bases through virtual metacarpal pivots, with more movement on the ulnar side. A temporary shape carries curvature through the hand-weighted tissue. This supports cup and flatten without curling the PIP or DIP joints or adding permanent bone, weight or topology changes. [Hand arch study](https://www.sciencedirect.com/science/article/pii/S0021929007004800) · [Rig audit](verification/rig.json)
- **Fingers and thumb.** Each finger has independent MCP, PIP and DIP flexion, with spread at the MCP. Actual spread tapers as MCP flexion increases. The coordinated mode generates a resting curl and approximates coupled DIP/PIP motion. The thumb has separate CMC flexion, palmar abduction and opposition roll plus MCP and IP flexion. These are calibrated engineering axes from the asset. They do not replicate every in-vivo carpal translation. [Active finger range study](https://pmc.ncbi.nlm.nih.gov/articles/PMC11436331/) · [In-vivo thumb CMC opposition](https://pubmed.ncbi.nlm.nih.gov/28888568/)
- **Motor and contact.** Up to 24 chart carriers fit in one existing UES publication. The bounded fingertip and object solvers return candidate joint objectives and residuals. They cannot write a pose. Fixed-radius segment checks detect some overlaps, and separate Blender checks count cross-digit intersection candidates and sampled object penetration. Palm, skin and collision feedback describe different tests. A clear proxy cannot certify actual contact or the path to it.

## Contact and deformation evidence

The nominal optimizer reached all eight thumb-to-fingertip proxy objectives in the tested conditions. Actual digit meshes still intersected on all eight nominal poses. The 72-pose clearance study varied pad approach direction, the other fingers' preshape and clearance. The guides include a separate 4.5 mm proxy clearance endpoint. Thumb-to-little cross-surface BVH candidates fell from 42 to zero on both hands, with an approximately 1.77 mm sampled pad gap and neighboring-finger overlap still present. Thumb-to-index candidates fell from 64 to 18 per hand. Neither is a qualified pinch. [Native clearance study](verification/clearance_study.json)

Two cylinder sizes and one box produced static proxy contacts. The spheres triggered overlap. Sampled skin and separate digit triangle evidence exposed overlap and gaps the proxies missed. No result establishes dynamic grasp, contact force, friction, or collision-free motion between samples. The palm corrective is a localized continuity adjustment and a maximum 6 mm surface displacement guard. It does not qualify knuckle or wrist volume. Deep curls still show cross-digit overlap and the flexed wrist can compress below one-third of bind triangle area in its low-area tail. [Per-case numeric evidence](verification/hand.json) · [Visual comparisons](verification/hand-comparisons.jpg)

## Verification

| Check | Result |
|---|---|
| Portable | 68/68 passed, including 10 new tests for chart bounds, target fitting, bilateral opposition, combined arm and hand parity, cancellation and reset. |
| Native joint trace | 2,250 Blender evaluations, 36 paths, five seeded held-out combinations, and less than 0.85 µm maximum wrist and digit head position error. Reset reproduced the sampled skin coordinates exactly. |
| Native visible UI | 48/48 passed. All seven guides visibly changed evaluated mesh geometry. Pause, comparison, the drawn object fixture, bounded cancellation, saved case identity and restoration passed. |
| Runtime sample | Headless motor, Blender mirroring and palm update took 16.08 ms median, 18.99 ms P95 and 24.06 ms max. This does not measure viewport FPS or per-subsystem memory. |
| Inherited regression | 337 R6 frames matched across independent reopens. All 294 BP8 clips and 11,593 frames replayed. |
| Integrity | 459 protected paths matched. The launcher, Python syntax, dependencies and Git whitespace passed checks. |

[Native guide report](verification/native.json) · [Visible fixture](verification/native-object.png) · [Inherited replay](verification/blender_regression.json)

## Reproduction and preservation

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
& $blender -b --factory-startup --disable-autoexec --threads 3 BlackPrince/BlackPrince_Master.blend --python-exit-code 19 --python BlackPrince/hand23/audit.py
& $blender -b --factory-startup --disable-autoexec --threads 3 --python-exit-code 19 --python BlackPrince/hand23/replay.py
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 19 --python BlackPrince/hand23/verify.py
& $blender -b --factory-startup --disable-autoexec --threads 3 --python-exit-code 19 --python BlackPrince/hand23/clearance_study.py
$suites = @('BlackPrince/hand23/tests','BlackPrince/arm22/tests','BlackPrince/shoulder21/tests','BlackPrince/ues2/tests','BlackPrince/ues1/tests','BlackPrince/ues/tests')
foreach ($suite in $suites) { & .\.venv\Scripts\python.exe -B -m unittest discover -s $suite }
& .\.venv\Scripts\python.exe -B -m pip check
& .\.venv\Scripts\python.exe -B -m BlackPrince.hand23.publication publish
& 'C:\Program Files\Python312\python.exe' -B -m BlackPrince.hand23.publication open --smoke
git -c core.safecrlf=false diff --check
git -c core.safecrlf=false diff --cached --check
```

The launcher makes verified disposable copies. The authoritative Master, owner-saved Lab, prior publications and historical reports are preserved. Close the review and use the UES-2.2 launcher to return to the previous interface. [Launch package and evidence manifest](verification/delivery.json) · [Baseline copies and hashes](baseline/)
