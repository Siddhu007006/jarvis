# UES-2.1 bilateral shoulder review

**Staged for owner testing. Shoulder anatomy remains unqualified.** The bilateral controller and a reversible front-rim correction are ready to review. A rear armpit fold and compressed skin triangles remain at high forward elevation. The authoritative Master and the owner-saved Movement Lab are excluded from experimental edits. The launcher reopens verified copies in a disposable directory. The [UES-2.0 framework closure](UES-2.0-CLOSURE.md) is separate.

## Open the Anatomy Lab

From the Jarvis repository in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.1\Open-MovementLab.ps1
```

Open **Black Prince → UES-2.1 Shoulder Anatomy Lab → Open Shoulder Review**. Choose a case and select **Run Selected Review**. Change **Movement speed** before starting. Use **Front**, **Side**, **Rear** or **¾**, and inspect both **Skin** and **Dressed**. The corresponding shoulder and limit arc are cyan on the left and orange on the right. The short red, green and blue arrows show the thorax reference axes. **Rim on · compare off** switches the localized correction at the same bone pose.

| Case | Owner checklist |
|---|---|
| Left shoulder | Watch the left arm raise and lower in the forward plane. Check that the right arm holds bind and the left contour remains continuous. |
| Right shoulder | Watch lateral elevation and descent. Check that the left arm holds bind and inspect the right armpit from the side. |
| Both shoulder girdles | Check lift, depression, protraction and roll while both arm directions stay near bind. Check the neckline and rear contour. |
| Axial rotation with elevation | Follow the change of humeral roll in both arms. Look for a sudden twist or pinched silhouette. |
| High elevation | Inspect the 120°, 150° and 160° targets from rear and three-quarter views, with and without the garment. Record the high forward fold as FAIL if visible. |
| Asymmetric combined targets | Check both arms moving along different paths, with smooth transitions and independent movement. |

The panel also supports manually setting anatomical targets for either side or both, then selecting **Apply Targets**. **Stop Sweep After Segment** finishes the current bounded move and discards later segments. **Reset** restores bind. **Exit to existing Movement Lab** restores the original action bindings, poses, shape values and visibility.

Record **PASS**, **FAIL** or **NOT TESTED**, add an observation and select **Save Owner Verdict** before changing the pose. The panel links PASS or FAIL to the completed case and pose revision. The [owner review checklist](OWNER_REVIEW.md) and per-session JSON in `owner/` are separate from [automated native evidence](verification/native.json). Closing without saving the scratch Blender file is sufficient.

## Anatomy and scope

The clavicle elevates and retracts at the sternoclavicular joint and rolls along its shaft. Scapular upward rotation, tilt and axial rotation arise from coupled sternoclavicular and acromioclavicular motion. The humerus changes both direction and axial roll relative to the glenoid. Plane, elevation, muscle loading and individual anatomy change their relationship. The references establish the types of motion and coordinate conventions. They do not provide Black Prince-specific weights or ranges. [Direct bone-pin measurements across three planes](https://pmc.ncbi.nlm.nih.gov/articles/PMC2657311/) · [ISB shoulder coordinate recommendations](https://isbweb.org/images/documents/standards/Wu%20et%20al%20J%20Biomech%20%282005%29%20981%E2%80%93992.pdf) · [Scapular motion variability review](https://pmc.ncbi.nlm.nih.gov/articles/PMC12398250/) · [Shoulder-girdle range review](https://pmc.ncbi.nlm.nih.gov/articles/PMC10078813/) · [Rotator cuff mechanics](https://pmc.ncbi.nlm.nih.gov/articles/PMC8111677/)

The rig has a clavicle-like bone per side with the humerus as its child. The weighted upper-arm helper lies down the humeral shaft and follows it. There is no independent scapular pivot or scapula-weighted chain. The chart uses a thorax reference, a clavicle lift/roll/protraction model and a virtual scapula orientation for glenoid motion and bounded humeral roll coupling. The actual rotations are published by the existing motor as one physical pose. The virtual scapula has no deformation weights. Clinical landmark calibration, independently weighted scapular translation, arbitrary spatial shoulder IK and whole-body coordination remain open. The source skeleton is sufficient for this controller experiment. The evidence does not establish that adding a weighted scapular helper would repair the skin.

Arm elevation is measured from arm-down, with the rig bind at 90°. The diagnostic envelope is 25–160°. Plane 0° is forward, 90° is lateral and up to 120° permits limited posterior extension. Adduction is supported toward the body in the selected plane. The profile tapers posterior reach and humeral roll at high elevation. It uses a versioned combined goal and pose-dependent coupling. The engineering envelopes exclude across-chest reach, elevation beyond 160° and arbitrary 3D shoulder axes. They express chart limits.

## Skin findings and trial disposition

- The skin-only renders expose the original bodice opening, which exists at bind. Both rear shoulder folds are visible with clothing hidden. The affected left rear faces include vertex triples `9790/9902/9877` and `4167/9872/9902`. Vertices there blend chest, clavicle and humerus weights across short edge loops. `BP4_ShoulderVolume_L/R` is a vertex selection or morph mask in this rig, so its numeric group weights do not identify a deforming bone. Bind-coincident edge splits and the intentional open bodice rim complicate local normal and volume measurements. [Prior topology audit](../M1.1-A/README.md) · [Axial fold localization](verification/axial_fold_study.json)
- The retained corrective uses six matched front-rim pairs identified by R6. It corrects only additional separation from the pin-matched bind, keeping a 0.4 mm allowance and a 5 mm displacement ceiling with a local face-orientation guard. At 150° lateral elevation the largest matched gap fell from 3.25 mm to 0.40 mm. The garment surface does not change when the shape is toggled at the same pose. There is no change to neutral skin geometry, bind topology, weights or authored shape keys. [R6 rim reference](../../verification/historical/R6/README.md) · [Same-pose comparison](verification/lateral-rim-isolation.jpg)
- Isolating ±15° of humeral axial rotation at 160° forward changed the compression pattern but left a visible fold. The 44-vertex posterior diagnostic trial raised the worst left triangle area from 6.4% to 18.3% of bind at 160°. The sharp fold remained and local skin self-overlap candidates rose from one to three. The trial stays excluded from the owner Lab. This is why the retained front-rim correction has a narrowly scoped acceptance claim. [Axial comparisons](verification/axial-fold-comparison.jpg) · [Posterior trial metrics](verification/posterior_trial.json) · [Posterior rear render](verification/renders/forward_160-posterior-trial-skin-rear.png)

## Evidence

| Verification | Result |
|---|---|
| Joint control | 28 paths, 2,306 evaluated Blender samples, 150°, 155° and 160° stress poses, independent and asymmetric targets. Maximum native elevation error 0.0013°. |
| Neutral preservation | Zero sampled coordinate delta in skin and garment after reset. Same-pose skin effect confined to the six rim indices. |
| Skin and garment | Front-rim separation improved. Visible rear fold and compression at 160° forward remain. At that endpoint the two patches each had 24 triangles below half bind area. BVH triangle-pair candidates were reported independently for skin/skin and skin/garment. Collision depth, physical contact and continuous collision clearance are unqualified. |
| Native playback | 20/20 checks in a visible Blender window. The smoke covers three bilateral high-elevation segments, continuous return to bind before a subsequent independent guide, visibility, axes, comparison, stale verdict refusal, reset and restoration. Owner testing remains pending. |
| Performance | Headless motor + Blender mirror + corrective, 2,306 samples at a simulated 30 Hz. Median 12.45 ms, P95 21.03 ms, max 103.19 ms. Process working set ranged from 339 to 762 MiB and private bytes from 355 to 1,226 MiB. These figures include the Blender process and its rendering allocations. Viewport FPS, VRAM and incremental per-component cost were outside this measurement. |
| Preservation | 337 R6 frames matched independently on the reopened Master and Lab, plus 294 BP8 clips and 11,593 frames replayed. The historical verdicts and known failures are preserved. |
| Code and integrity | 50/50 portable Black Prince tests passed; 10 Python files compiled; dependency check passed. All 188 protected hashes match. Git status outside the authorized scope matches the recorded before-state. |

[Physical metrics](verification/shoulder.json) · [Inherited native replay](verification/blender_regression.json) · [150° lateral views](verification/lateral_150-comparison.jpg) · [160° forward views](verification/forward_160-comparison.jpg) · [Native Blender screenshot](verification/native-high.png)

Reproduction commands from the repository root:

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/shoulder21/tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues2/tests
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues1/tests
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues/tests
& .\.venv\Scripts\python.exe -B -m pip check
$blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
& $blender -b --factory-startup --disable-autoexec --threads 3 --python-exit-code 19 --python BlackPrince/shoulder21/replay.py
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 19 --python BlackPrince/shoulder21/verify.py
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 19 --python BlackPrince/shoulder21/verify.py -- --fold-study
& .\.venv\Scripts\python.exe -B -m BlackPrince.shoulder21.publication publish
& 'C:\Program Files\Python312\python.exe' -B -m BlackPrince.shoulder21.publication open --smoke
git diff --check
```

To return to the previous working interface, close the disposable review and use the existing UES-2.0 launcher. Before-state governance file copies, protected hashes and Git status are retained under [baseline/](baseline/). UES-2.2 stays at the owner gate.
