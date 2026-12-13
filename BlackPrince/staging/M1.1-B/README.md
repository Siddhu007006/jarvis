# M1.1-B elbow, forearm and wrist review

**Staged for owner visual verification.** The owner rejected M1.1-A for worse shoulder twisting and authorized deferral. Neither rejected shoulder candidate was used to build this pair. The authoritative R6 character and the verified BP8 Lab backup are the source assets. The only component reused from M1.1 is the portable body command contract.

## Owner handoff

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\M1.1-B\Open-MovementLab.ps1'
```

Open **Black Prince → Arms and hands → Elbow to wrist**. Select a movement and **Left**, **Right**, or **Both**, then choose **Play**, **Pause**, or **Inspect pose**. Each side also has continuous elbow, forearm, wrist flexion and deviation sliders. A fixed legacy BP8 stance keeps the shoulder out of the test. **R6 neutral** restores the approved authored frame. The **BP8 library** retains the prior gestures and reports.

Use a close-up of the elbow, forearm or wrist from **Front**, **Rear**, **Side**, and **3/4**. **Isolate skin** and **Same bones without skin correction** toggle matched comparisons. **Use current wrist** captures a world-space target. Move the elbow, then select **Solve wrist** to return to the target using the hinge. Targets outside its arc return a measured error.

Review slow flexion and the repeated bend on both sides, especially the inner compression and outer silhouette at deep flexion. Compare pronation and supination at elbow angles of 25°, 70°, and 110°. Inspect the wrist in flexion, extension, radial and ulnar deviation, and circumduction. Finish with combined and asymmetric movements. Pause a corrected test, choose **PASS**, **FAIL**, or **NOT TESTED**, and **Save owner review**. It records the precise request, measured pose, and asset hash separately from the model. The checklist covers 33 side-and-movement combinations.

## Implementation

- The MCP landmarks identify the radial and palmar directions. The elbow bends on its own mirrored hinge. Pronation uses an anatomical thumb-up reference, the existing mid-forearm helper, and graduated rotation of the skin along the shaft. The wrist uses two independent bend axes in the rotated forearm frame. The controller projects a wrist target onto the current hinge arc while retaining the upstream pose.
- The local skin corrective groups bind-coincident points for calculation, distributes shaft twist, blends wrist bend around a shared pivot, and limits elbow-volume adjustments where they deepen a fold. It uses a bounded inverse of the measured skin transform. A temporary seam-weld experiment produced visible dimples and was rejected. The released pair keeps mesh topology, UVs, rest axes and original weights intact. The new shape is dormant during preserved playback.
- This implementation uses fixed test bounds of 0–138° elbow, 75° each direction for forearm rotation, 62° extension to 68° flexion, and 19° radial to 32° ulnar deviation. Simultaneous wrist directions share an elliptical envelope, so a combined request can return LIMITED. These are engineering command bounds for this rig. Owner visual acceptance defines the usable range. [Clinical elbow reference](https://pmc.ncbi.nlm.nih.gov/articles/PMC6555111/) · [Wrist motion axes](https://pmc.ncbi.nlm.nih.gov/articles/PMC3016043/) · [Forearm and wrist rotation](https://pmc.ncbi.nlm.nih.gov/articles/PMC4117694/)

## Evidence and remaining issues

- `verification/motion_verification.json` and `continuous_motion_samples.jsonl` contain 2,430 motion samples, 32 deterministic unseen poses, and reachable, unreachable and limited requests. The samples independently measure four angles and validate that upstream bones, clothing and out-of-patch vertex changes stay within scope.
- `verification/twist_profile.json` measures actual skin roll and radius in three rings at 25°, 70° and 110° elbow flexion. All 24 tests show progressively greater rotation toward the wrist. The topology is sparse between the mid-forearm and wrist rings, so this sampling does not certify all surface detail.
- `verification/bp8_distal_screen.json` shows the 44 relevant BP8 distal waypoints projected onto a fixed shoulder stance. It preserves historical verdicts and separately lists 40 historical shoulder cases. The original 294 BP8 clips remain available and every one of their 11,593 saved frames replayed during regression. All 337 approved R6 authored frames exactly matched their evaluated mesh and bone poses in the reopened pair.
- `verification/review_release/` has four-view still comparisons and raise-and-lower, forearm-roll, and combined wrist videos. Left halves are untreated skin using the same new joint poses. Right halves show the released correction. The geometry screen passed 24 of 30 sweep and side combinations. Six combinations flagged deep elbow compression during the full or repeated bend. Some deep-elbow folds and the crease near the wrist junction remain visible. The geometry P05 and low-area diagnostics are useful for locating them and do not establish visual qualification.
- `verification/native_distal.json` records actual Blender 5.3 UI verification. `verification/owner/distal_manual.json` is the separate, unfilled owner checklist. `../../backups/M1.1-B_before/manifest.json` pins the preservation set. The retired weld trial is held under verification evidence.
- Shoulder twisting, high-elevation volume loss and garment gaps remain deferred, with no change to shoulder qualification. M1.1-C is pending explicit owner approval.

The updated pair remains staged. The active project is still the prior consolidated R6/BP8 pair.
