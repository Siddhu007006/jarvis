# UES-2.3-R1 palm and adaptive grasp review

**Partially complete and staged for owner testing.** R1 visibly smooths the palm arch, preserves bind and replaces the fingertip-only fit with a stationary-object approach, seating and closure sequence. Grasp acceptance remains open. The evaluated skin still shows crossings between fingers and gaps at the palm.

## Preserved owner evidence

The [original UES-2.3 owner file](../UES-2.3/owner/ues23-459f8bfa81ec447cb5f9679855fd999e.json) contains 14 entries with 10 distinct runs, including a saved **FAIL** for the left cylinder guide. The saved left palm guide has **PASS** for its run, alongside the owner's subsequent report that it formed a triangular or reverse-V shape. The original file and its byte-identical backup retain both the original outcomes and their reached motor traces. A motor reaching its target only establishes motion. [Exact attribution and follow-up](owner_audit.json)

## Engineering findings

- The pinned hand has wrist and digit bones and weighted skin. The non-thumb metacarpals lack independent deform bones. The earlier chart displaced virtual MCP bases and pulled a separate, strongly hand-weighted skin patch toward its arch. Its higher bend compressed the visible transition. R1 uses the same smooth asymmetric transverse arc for MCP transforms and weighted palm tissue. The longitudinal component begins at the carpal boundary and advances gradually. The shape transports both skin normals and thickness, blends into the native finger roots and leaves bind untouched. Published CMC motion and visual arch studies informed the progression and greater ulnar movement. The parameters are calibrated to this mesh. [In-vivo metacarpal rotations](https://pmc.ncbi.nlm.nih.gov/articles/PMC3788642/) · [Visual palm arch measurements](https://pubmed.ncbi.nlm.nih.gov/18641977/)
- The original contact solver projected each fingertip onto the closest point of a fixture held far beyond the MCP row. The fixture then followed the wrist on every pose revision. This lets fingertips meet the object without either a palmar seat or an opposing thumb. R1 anchors the object in rig space. Each signed-distance surface guides multiple independently fitted samples per digit, including the thumb. The same solver handles cylinders, spheres and boxes. When necessary, existing shoulder, elbow, forearm and wrist goals place the palm. Far targets or fits outside the supported chart are reported as unreachable. [Observed human grasp coordination](https://pmc.ncbi.nlm.nih.gov/articles/PMC11810514/)
- Endpoint-only fitting initially worsened some collisions. The archived trials show why the shipped diagnostic checks a calibrated exterior open hand before seating and limits finger closure to sampled clear progress. A read-only estimate uses bind vertices and their audited skin weights. Blender separately checks final skin vertices, triangle centers, edge midpoints, finger-to-finger BVH candidates and sampled path penetration. The model still has no continuous collision certificate, force, friction or object manipulation. [Initial wrap](verification/initial-wrap/r1.json) · [Skin-fit trial](verification/skin-fit-trial/r1.json) · [Intersecting open-seat trial](verification/seat-without-open-check/r1.json)

## Observed results

| Check | Outcome |
|---|---|
| Palm contour | The high-stress three-quarter render shows a smoother transition with less triangular bunching. At the 23° transverse / 15° longitudinal pose, palm triangle-area P05 rose from **90.2% to 94.5% of bind**. The thinnest sampled left band rose from about 88% to 97% of bind. At the owner's saved 17°/3° endpoint triangle-area P05 declined from 94.2% to 90.9%. Some neighboring finger overlaps increased. These local measures do not establish enclosed volume on the open, split mesh. |
| Cylinder | In the 23 mm radius reference case, measured object penetration at the endpoint fell to zero on both sides and the thumb entered the near-contact band. The palm still gapped and neighboring digits produced 101 cross-surface BVH candidates per side. The old pose missed thumb and palm coverage. |
| Other shapes | The 25 mm sphere showed only 0.04 mm sampled object intrusion per side but still had two cross-digit BVH candidates per side and incomplete palm coverage. The tilted box had up to 2.73 mm of sampled surface intrusion. All 12 cases remain unqualified for grasp. |
| Path and reset | 1,514 evaluated grasp-path samples across six fixtures and two hands. The independent bind-start runs had zero sampled vertex penetration. The sequential visible box, size and both-hands guides reported path interference from their existing poses. Endpoint triangle samples and self-intersection checks still record failures. Reset restored sampled bind coordinates exactly. |
| Performance | 1,739 headless motor, mirror and palm updates. Median 15.33 ms, P95 19.46 ms, max 29.81 ms. The per-tick measurement excludes solver setup, render and UI overhead. |
| Prior assets | Independently reopened Master and Lab matched all 337 R6 frames. All 294 BP8 clips and 11,593 frames replayed. The published prior stages, accepted assets and owner evidence remain preserved. |
| Workflow and tests | 76/76 portable tests and 51/51 visible Blender workflow checks passed. The smoke exercised all six guides, fixture identity and stationary placement, size changes, independent sides, same-pose comparison, reset and cleanup. |

[Per-case measurements](verification/r1.json) · [Palm comparisons](verification/palm-comparison.jpg) · [Grasp comparisons](verification/grasp-comparison.jpg) · [Box close-up](verification/renders/box-detail-skin-radial.png) · [Native GUI evidence](verification/native.json) · [R6/BP8 native regression](verification/blender_regression.json)

## Owner test

From the Jarvis repository:

```powershell
& .\BlackPrince\staging\UES-2.3-R1\Open-MovementLab.ps1
```

Open **Black Prince → UES-2.3-R1 Hand Anatomy Lab → Open Palm and Grasp Review**. There are six guides, including the palm, each object shape, a two-size comparison, and left/right execution. The object controls change physical dimensions, angle and target offset. Use **Palm**, **Dorsal**, **Thumb side** or **¾**. **Skin** and **Dressed** toggle geometry visibility. **Correction on · compare off** compares the palm at the same bone pose. **Cancel** stops after the bounded segment. Save your verdict before moving the pose. [Owner checklist](OWNER_REVIEW.md)

## Verification commands

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
& $blender -b --factory-startup --disable-autoexec --threads 3 --python-exit-code 19 --python BlackPrince/hand23r1/replay.py
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 19 --python BlackPrince/hand23r1/verify.py
& $blender -b --factory-startup --disable-autoexec --threads 3 --python-exit-code 19 --python BlackPrince/staging/UES-2.3-R1/verification/render_box_detail.py
$tests=@('BlackPrince/hand23r1/tests','BlackPrince/hand23/tests','BlackPrince/arm22/tests','BlackPrince/shoulder21/tests','BlackPrince/ues2/tests','BlackPrince/ues1/tests','BlackPrince/ues/tests')
foreach ($suite in $tests) { & .\.venv\Scripts\python.exe -B -m unittest discover -s $suite }
& .\.venv\Scripts\python.exe -B -m pip check
& .\.venv\Scripts\python.exe -B -m BlackPrince.hand23r1.publication publish
& 'C:\Program Files\Python312\python.exe' -B -m BlackPrince.hand23r1.publication open --smoke
git -c core.safecrlf=false diff --check
git -c core.safecrlf=false diff --cached --check
```

To return to the prior review, close this disposable session and launch UES-2.3. The authoritative Master and owner-saved Lab remain unchanged. The [baseline copies](baseline/) and [delivery manifest](verification/delivery.json) retain recovery and verification information.
