# M1.1-A structural shoulder review

**Staged for owner visual review.** The prior M1.1 candidate was rejected and has not been promoted. This candidate changes the live shoulder articulation and deforming skin surface on both sides. The authoritative Master, previous files and owner evidence remain at their original paths.

## Launch

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\M1.1-A\Open-MovementLab.ps1'
```

Open **Black Prince → Arms and hands → Shoulder A**. Select a review case and use **Play sweep**, **Pause** or **Peak**. The elevation, plane and axial rotation sliders operate independently for the two shoulders, so you can combine them. Plane 0 starts a forward path. Plane 90 starts a lateral path. Both paths curve toward the scapular plane near overhead. The measured elevation is displayed separately.

Use **Front**, **Rear**, **Side** and **Three-quarter**, then select **Left**, **Right** or **Both** for the close-up. **Isolate skin** hides the garment and other obscuring meshes temporarily. **Same pose without correction** keeps the current bones and switches off the structural skin adjustment for comparison. Use **R6 neutral** to restore the approved authored frame 1. The **BP8** tab retains the original animations for the R6 and BP8 regression review.

Review each side through 0°, 30°, 60°, 90°, 120°, 135°, 150°, 160°, 170° and 175°. Check forward, lateral, intermediate and axial-rotation poses, then bilateral and asymmetric paths. Inspect the armpit and shoulder silhouette while raising and lowering the arms. The two original open bodice edges remain exposed in skin-only mode. Inspect them again with the garment visible to check coverage. Pause a corrected pose, choose PASS, FAIL or NOT TESTED, note the visible defect and angle if needed, then **Save owner review**. Use the review action to keep the verdict separate from the Blender file. No promotion is authorized by a numerical gate or by the review tool alone.

## Findings and changes

- The cut was reproducible with clothing hidden. Per shoulder, 30 of 32 topological boundary edges next to the socket had bind-coincident partners. The two unmatched edges are underneath the front bodice. The underlying axilla has continuous geometric coverage after treating the coincident edges as the same position. There was no evidence that adding arbitrary flesh was required at the visible shoulder joint.
- Existing linear blend weights mixed the clavicle, humerus and chest across short edge loops. At high forward elevation some triangles fell to about 14% of their original area. These folds exist in the skin surface. The former rim residual moved the garment landmarks while leaving those loaded folds essentially intact.
- The controller uses a separate clavicle elevation axis, bounded retraction and posterior tilt, and coordinates the forward and lateral paths near overhead. The scapular contribution is approximated through the existing clavicle, since the rig lacks an independent scapula chain. The upper-arm target remains a measured thorax-relative elevation. No resting bone or weight-group data was replaced.
- The structural deformation operates on approximately 210 source vertex indices per side. It regularizes local weights on the geometrically connected patch, blends center-of-rotation and localized dual-quaternion transport, and applies bounded rest-length, curvature and triangle-area corrections. It solves the corrective back through the original linear skin matrices. The three garment-rim landmarks are handled separately, after volume transport. The scoped seam weld is applied only during live review for normals continuity. The structural volume correction stays off through 92° and fades in to full weight by 137°. The smaller garment-rim adjustment begins at 76°. At or below 70°, comparison frames have identical pixels. Stored bind topology and UVs remain intact.
- The skin and silhouette look rounder in inspected overhead views. Some shading folds and a side-view crease are still visible, especially near the upper end. This handoff is for owner visual review and makes no claim of defect-free poses at every angle. `shoulder_release_checks.json` reports remaining landmark gaps, area tails and adjacent pose changes. The simulation is Blender-side and does not claim anatomical or runtime validation outside the tested envelope.

The shoulder coordination is informed by [measured multiplanar shoulder motion](https://pubmed.ncbi.nlm.nih.gov/19181982/) and [overhead scapulohumeral rhythm](https://pubmed.ncbi.nlm.nih.gov/19395283/). Local rotation transport builds on [dual-quaternion skinning](https://users.cs.utah.edu/~ladislav/dq/) and [center-of-rotation skinning](https://binh.graphics/papers/2016s-cor/). The 175° diagnostic cap identifies a tested controller envelope, pending visual acceptance.

## Verification and artifacts

- `verification/baseline.json`, `bind_boundaries.json`, `baseline/` and `roll_study/` contain the skin-only fault reproduction, topology, original weights, shoulder axes, and raised-arm roll inspection. Variant renders and results document the rejected transport trials.
- `verification/review_handoff/` has front, rear, side and three-quarter comparisons with clothing on and off. `forward_skin_comparison.mp4` and `lateral_dressed_comparison.mp4` play the full raise and lower. The left half is the same live bone pose with the structural correction off, and the right half shows the corrected skin.
- `verification/shoulder_release_checks.json` and `shoulder_release_samples.jsonl` record 3,513 evaluated steps across nine elevation sweeps and two combined paths. They include actual angle, mesh outside the correction patch, local triangle area, rim distance and sample continuity. Both videos were independently decoded.
- `verification/regression.json` records independent reopen and exact mesh/bone replay at all 337 authored R6 frames and BP8 replay at all 11,593 diagnostic frames. The saved structural key is an inactive bind copy. The scoped weld is disabled during original playback.
- `verification/native_review.json` records the Blender 5.3 UI smoke. `verification/owner/shoulder_manual.json` stores the separate owner results. The smoke writes to its own isolated report.
- `../../backups/M1.1-A_before/manifest.json` pins the prior Model, Lab, M1.1 candidate and owner report. The active files were never replaced. The staged Lab derives from the verified pre-owner-save M1.1 backup. The rejected owner-saved copy is preserved separately.

Stop after owner review. Do not start another body region or promote the candidate until the owner explicitly accepts it.
