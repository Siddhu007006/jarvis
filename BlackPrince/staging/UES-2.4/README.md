# UES-2.4 Head and Neck Anatomy

**Status** — Staged for owner testing. The active Blender assets are preserved. See the [owner checklist and launcher](OWNER_REVIEW.md) and the [hand-phase scoped closure](UES-2.3-CLOSURE.md).

## Anatomy and source rig

The pinned Blender audit found two deforming cervical pivots, `chest → neck → head`, separated by 38.56 mm between the neck and skull pivots. The skin has 163 vertices carrying neck weight and 3,189 carrying head weight. The clothing has 996 neck-weighted and 739 head-weighted vertices. Head descendants include the existing facial and hair attachments. The 1,016-vertex spatial neck-band audit found 298 raw boundary edges in the original segmented skin mesh. These counts include original openings and split edges, so they do not establish a deformed seam defect. See [Blender rig audit](verification/rig.json).

Healthy human motion couples axial rotation and lateral flexion differently at upper and lower levels. Segment contributions also vary with flexion and extension. The source rig can stage regional controls using its existing pivots. Independent upper cervical, subaxial or soft tissue anatomy requires further source and visual evidence. References: [Ishii et al. on 3D lateral bending](https://pubmed.ncbi.nlm.nih.gov/16418633/), [Anderst et al. on dynamic flexion and extension](https://pubmed.ncbi.nlm.nih.gov/24210579/), [3D segmental rotation study](https://pubmed.ncbi.nlm.nih.gov/23847675/) and [systematic review](https://pubmed.ncbi.nlm.nih.gov/36496482/).

## Implementation

The anatomical chart wraps the published hand-and-arm FK and carries the original canonical hierarchy through the existing UES continuous motor and sole pose publisher. Skull, lower-neck and thorax controls use pitch, axial turn and tilt in a bind-calibrated rig frame. The neck-to-skull coupling varies with direction and neck pitch. The thresholds are asset-specific engineering limits for this review.

| Control | Pitch | Axial turn | Tilt |
| --- | ---: | ---: | ---: |
| Neck | ±24° | ±18° | ±17° |
| Head | ±23° | ±35° | ±13° |
| Upper spine | ±8° | ±10° | ±6° |

Combined targets use smaller ranges. The chart checks the entire spline control polygon against a convex envelope before execution. The aim solver accepts feasible rig-space points and solves a skull-facing ray. It leaves eye articulation and established companion behavior outside this phase. Feasible cervical retargeting carries position, velocity and acceleration into the replacement trajectory. An active arm trajectory must settle before retargeting. The inherited 24-objective publisher limit remains enforced when objectives are combined.

A disposable shape transports the blended neck band's radial thickness through the existing source weights. It affects 133 skin vertices, uses a face-normal guard and leaves neutral and pre-existing keys intact. Tests exercise it on and off. It is off by default pending owner comparison. Depth, garment response and hair physics require further work.

## Verification and limitations

- [Native Blender measurements](verification/cervical.json) cover 16 poses and 699 evaluated samples. The largest cervical and attachment bone-position error was below 0.4 µm. The recorded neutral mesh reset was exact. The unseen spatial target resolved within 0.002°. Headless timing includes the motor, Blender mirror, active corrective and dependency graph. The measured median was 12.4 ms and P95 was 17.9 ms. Timing excludes render FPS, probes and full application load.
- See [front, rear, side and three-quarter comparisons](verification/renders/). I inspected the side extension pair and front and rear rotation views. The corrective changed submillimeter regions in the two rendered combined poses, with little visible change at the rendered scale. On those poses the skin patch area P05 improved from 0.576 to 0.582 and 0.657 to 0.671. Single-axis cases still include compression. At the extension endpoint, sampled collar BVH triangle overlap candidates increased from 496 to 509. Neutral had 160. Reported overlaps are diagnostics, with no depth, contact safety or continuous collision claim. There were zero hair candidates against the sampled neck skin patch in this test. Hair-to-garment overlap and hair physics remain unqualified.
- [Independent legacy replay](verification/blender_regression.json) matched all 337 R6 frames and replayed 294 BP8 clips covering 11,593 frames. BP8 historical technical failures and all previously deferred anatomical defects retain their earlier status.
- [Native viewport evidence](verification/native.json) records an independently reopened Blender GUI session, all seven guided cases, evaluated intermediate poses, retarget, immediate isolated verdict persistence and cleanup. Automated UI checks use the Blender operators that the buttons call. Owner visual review remains pending.

## Reproduction and rollback

Use the pinned Master with Blender 5.3 and run `head24/audit.py`, `head24/verify.py` and `head24/replay.py` using `--disable-autoexec --python-exit-code 19`. The review recipe binds the evidence and implementation files to the exact source hashes. The integrity and command record is [delivery.json](verification/delivery.json).

Exit the staged review or use the preceding hand-phase launcher to return to its controls. This phase stores the current active pair and the previous governance file bytes in [baseline](baseline/). Both active Blender assets are preserved, and restoration does not require overwriting either one. Keep the closure record and native evidence for future review.
