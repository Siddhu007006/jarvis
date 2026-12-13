# M1.1 upper-limb candidate

**Partially complete. Ready for owner review.** Review both staged Blender files together. The active Master and Lab, all originals, and accepted evidence remain in place. Only upper-limb systems changed in the candidate. Head and neck implementation has not started.

## Open the owner lab

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\M1.1\Open-MovementLab.ps1'
```

In the **Black Prince** sidebar choose **Arms and hands**. **M1.1** shows generated scenarios, a wrist target in metres, a grip primitive and radius in millimetres, and measured status. **Joints** has independent anatomical sliders and exposes the live shoulder correction. **BP8** has the previous clip library, including its paired armature and shape actions. Use **Region close-up** for shoulder inspection and **Hand close-up** after choosing the corresponding hand. Use **Reset neutral** between visually compared scenarios. Owner records include the exact requested and accepted pose, debug distances, scenario, and file hashes. Save within the candidate Lab; the reports are separate from Blender.

## Review checklist

- Run each side at 145°, 153° and 160° on both shoulder axes. Inspect the front, side and three-quarter view, the skin-to-garment seam, outer shoulder and armpit. Use the sliders to verify intermediate poses and an asymmetric raised-arm case.
- Run **Reach toward hips and skirt**, **Reach behind hips**, and **Opposing hands across midline**. Confirm the controller visibly stops before the full requested crossing. Check the returned status and the actual remaining surface intrusion.
- Run both sphere and cylinder radii on each hand. Check pad contact and whether the fingers cross the object silhouette. Try a different radius using **Solve object grip**. Check thumb-to-index and thumb-to-little-finger separately.
- Compare **Dynamic palm contact**, **Dynamic clasped hands** and **Dynamic fingertip contact**. Play the R6 clap and prayer in BP8 for the previously accepted motion. In BP8 also check crossed arms, clasped hands and interlocked fingers.
- Record PASS, FAIL, or NOT TESTED and an observation in the matching panel. Automatic and visual acceptance are independent. See `verification/owner/m1_1_readiness.json` for the 42-case checklist and `verification/owner/readiness_matrix.json` for the BP8 checklist.

## What changed and what the checks establish

| Area | Recorded result |
| --- | --- |
| Shoulder | Forty-eight matched intermediate, end-range and bilateral poses. Worst three-rim-landmark gap fell from 9.30 to 4.06 mm. The residual touches only the ten localized R6 skin vertices and leaves neutral geometry, outer vertices, clothing and weights intact. Visual comparisons retain a side-view crease at high forward elevation, so the shoulder correction needs owner review and possibly further work. |
| Reach and guards | Feasible wrist targets on both sides landed within 4.5 mm in the targeted tests. A target outside the workspace returned UNREACHABLE. The sampled skirt and rear-hip sweeps stopped instead of following the full trajectory. Three known hand-crossing probes had 16.85–23.50 mm of unprotected sampled overlap and stopped below 3 mm. The guard uses finite evaluated skin and garment samples; it cannot guarantee continuous clearance. |
| Adaptive grips | Both hands on sphere and cylinder radii 22 and 35 mm met the pad and sampled depth limits. Worst object depth was under 0.8 mm. The primitive is staged from hand geometry and fixed during the solve. This demonstrates static pad contact, with no force or grasp stability measurement. Thumb-to-index, middle and ring reached sampled pad contact. Thumb-to-little missed by about 20.4 mm on both sides. |
| Bilateral | A generated fingertip case reached a 3.12 mm gap; the dynamic clasp missed with 7.37 mm, and the dynamic palm case stopped with a 46.92 mm gap. The controller differentiates intended pad contact and intersection. Original clapping and prayer still replay exactly. |
| M1.1 qualification | 38 automatic PASS and 4 FAIL on the 42 owner scenarios. Sixteen deterministic previously unseen feasible configurations reached their pose. Owner visual results are pending. |
| BP8 interpretation | All 294 original motions independently replayed over 11,593 frames. The new pose controller screened the same scenarios at requested endpoints: 17 endpoint passes, 18 approximations, 253 failures, 2 unsupported, and 4 exact authored replays. Endpoint passes are not full trajectory passes. Historical first failing gates were 189 deformation, 48 collision and 16 contact. 116 cases point to a supporting-arm deformation, so many distal fail labels should not be read as separate finger defects. |
| Preservation | All 337 approved R6 frames match the original evaluated mesh and bone poses. All named original action slots and curves in both files match. The active Lab had a newer owner save with playback-state and texture-path differences. It was backed up. The staged Lab uses the hash-verified BP8 copy, whose rig, curves and packed textures match the owner save. |
| Blender UI | Real Blender 5.3 window with original playback, high-angle controls, live slider callback, grip fixture and feedback, owner report and separate combined verdict. The active authoritative pair was not replaced. |

The historical gate thresholds were retained. The new grip solver uses a tighter 0.8 mm sampled object-depth threshold. The body, cloth and opposing-hand adapter uses dominant-weight surface partitions, proximity and overlap, with a 3 mm sampled depth guard and an explicit fallback for unavoidable start contacts. Crossing triangles, deep containment, short between-sample motion and soft tissue physics remain limitations. Cylinder and sphere results cannot be generalized to arbitrary meshes or dynamic grasp forces. The public command and units are in `verification/control_manifest.json`. See the project digital body architecture for future layers.

## Reproduce core checks

Use Blender 5.3.0 and the staged path as `$stage`.

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
& $blender -b --disable-autoexec --python-exit-code 44 --python "$stage\verification\verify_candidate.py"
& $blender -b --disable-autoexec "$stage\BlackPrince_MovementLab.blend" --python-exit-code 43 --python "$stage\verification\exercise_motor.py"
& $blender -b --disable-autoexec "$stage\BlackPrince_MovementLab.blend" --python-exit-code 46 --python "$stage\verification\screen_motions.py"
& $blender --disable-autoexec "$stage\BlackPrince_MovementLab.blend" --python-exit-code 52 --python "$stage\verification\native_m1_lab.py"
```

Open `verification/regression.json`, `qualification.json`, `motor_trials.json`, `historical_failure_inventory.json` and the front, side and three-quarter image sheets in `verification/renders/` for evidence. Reversion of the unapproved candidate requires no active file replacement. Use the archived before-state in `backups/M1.1_before` if a protected file has to be recovered. Await explicit owner acceptance before promoting the pair or starting another anatomical phase.
