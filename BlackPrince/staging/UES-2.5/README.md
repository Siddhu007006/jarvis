# UES-2.5 ocular articulation

**Staged for owner review.** See the [launch command and checklist](OWNER_REVIEW.md) and [UES-2.4 closure](UES-2.4-CLOSURE.md).

## Source and anatomy

The native Master has two head-relative eye hierarchies. The parent helpers `eye_L` and `eye_R` carry no body weight. `eyeR_L` and `eyeR_R` drive 506 and 485 rigidly weighted skin vertices and are the archived VRM 1.0 left/right eye bindings. Each weighted patch uses the original skin texture and contains approximately 312 polygons. Those eye surfaces are shallow, about 6.6 mm thick in rig Y, with their weighted surface more than 29 mm in front of the original pivots in bind. Preserve Volume, eye reproportioning and face replacement are unnecessary for the staged test. The source look-at type is bone. The archived look directions have no morph bindings. [Rig audit](verification/rig.json).

The source contains bilateral `vrc.v_blink`, side-specific mapped `ウインク1L` and `ウインク1R`, and alternate eye shapes. The mapped wink keys also contain deltas beyond their respective lid areas. A localized scratch copy of each uses a tapered orbital mask, preserving upper/lower lid and lash motion together while excluding unrelated facial areas. Each localized shape has about 521 supported vertices. Independent upper-versus-lower eyelid control and physically resolved lid wrapping are unsupported on the current source. The most closed setting reaches the localized source closure. Source keys, weights, textures, topology, iris/pupil appearance and bind matrices remain preserved.

The two independent gaze rays reflect binocular vergence. A shortest rotation from bind forward prevents an arbitrary roll axis. A small, bounded downward-gaze lid adjustment uses the existing authored travel and fades out at full closure. The human studies inform the coordinate and coupling choices. The preview limits, pursuit speed and lid behavior are asset-specific diagnostic choices. [Three-dimensional saccade and pursuit kinematics](https://pmc.ncbi.nlm.nih.gov/articles/PMC3345270/) · [Binocular fixation and vergence](https://pubmed.ncbi.nlm.nih.gov/8351841/) · [Upper eyelid kinematics](https://pubmed.ncbi.nlm.nih.gov/1993591/).

## Control and verification

The staged UES chart holds two eye objectives, a rig-space point and a fixation blend in the existing committed snapshot. The semantic point and blend carriers never rotate the underlying helper bones. The same snapshot drives the eye bones and scratch lid shapes. Eye-only, head motion under fixation, and combined head/neck tracking share the unchanged base UES publisher. Each eye remains at its source pivot. The horizontal and vertical diagnostic limits are ±12° and ±9°, with an elliptical combined limit. Spatial requests outside the supported binocular envelope are rejected. The nonlinear fixation path is screened at 13 points, with a runtime angular cap. Continuous clearance is open.

| Verification | Observed result |
| --- | --- |
| Character geometry | Exact neutral reset, both eye pivots within 2 µm of the committed transforms during all 449 headless samples |
| Fixation | Held the point during a head and neck movement to within 0.000001° in the mathematical ray measurement. Measured convergence was 13.71° at 0.25 m and about 1.91° at 1.8 m |
| Runtime | 6.34 ms median and 8.24 ms P95 in headless Blender for tick, pose mapping, lid update and dependency graph. Display FPS and planning are outside that timing |
| Regression | All 337 approved R6 frames matched after independent reopen. Replayed 294 BP8 clips across 11,593 frames. Historical BP8 defects remain |
| Native Lab | Independent Blender GUI reopen, evaluated motion, target marker, immediate trace-bearing verdicts and neutral restoration. Automated verdicts are separate from owner verification |
| Privacy and assets | Disposable local Blender session with immutable source file hashes. No webcam or autonomous attention inputs |

I inspected front and three-quarter neutral, partial closure, full closure and eye-rotation renders. The closing silhouettes read as closed, with a narrow light seam at parts of the lid line. Full sealing is unqualified. The sampled shallow eye mesh advances up to about 4.6 mm in an extreme horizontal turn, and sampled overlap candidates in some yaw and closure cases exceed the 20 per eye seen in bind. The BVH counts include mesh contacts and candidate triangle overlaps. They do not measure intersection depth or qualify collision-free operation. The visible source eyelash motion still needs owner review, particularly combined with diagonal gaze. No claim is made for real physiological saccade timing. [Measured cases](verification/ocular.json) · [Renders](verification/renders/) · [Native checks](verification/native.json) · [Playback verification](verification/blender_regression.json).

## Rollback

Exit the ocular review to return to the inherited Lab. Use the UES-2.4 launcher for the previous published scope. The active Master and owner-saved Movement Lab are preserved in place. The exact before-state copies and SHA-256 manifests are under [baseline](baseline/). The run and integrity evidence is in [delivery.json](verification/delivery.json).
