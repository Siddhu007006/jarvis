# UES-2.6-R2 facial reconstruction

**Partial result staged for owner review.** Brow and cheek reconstruction reached the measured movement objectives. The left orbital fold remains unresolved, and both lid paths remain unqualified for that defect. UES-2.6 remains open. [Owner review](OWNER_REVIEW.md).

## Root-cause investigation

R1 was rejected visually by the owner. Its protected owner directory contained no saved R1 verdict JSON. The general rejection and the original UES-2.6 saved brow PASS remain separate evidence. The owner-reported combined endpoint was recreated from the R1 guide: 68% left closure and 28% right closure, with the original gaze and facial activations.

The model has two independent textured **46-vertex eyebrow strips**. The earlier fields were centered on nearby skin and fell off along parts of those strips. The wide difference between local maximum and the actual region's median explained the small movement. The cheek fields were concentrated near the lower orbit, and compression moved mostly in depth. Its lateral contour barely moved. The motor reached the requested activation. R2 therefore binds physical field directions to the source brow arch and distributes a cheek plateau over the visible cheek and silhouette, preserving the lower-face boundary. [Topology, input isolation and source key audit](verification/audit.json).

The left orbital defect appears with eye closure alone. It reproduces in the original authored wink at 68%, the equivalent UES-2.5 lid adapter, the UES-2.6 composition, and R1 with its limiter on or off. Equal 68% closure produces corresponding distortion on both eyes. Eyeball rotation, isolated cheek lift, isolated periocular tightening, isolated brow motion and the facial limiter at neutral did not reproduce the visible bulge. Camera rays over the visible fold hit the main 914-vertex facial skin island, and the lash-line witness hit a separate 21-vertex island. Several source triangles at the fold moved downward about 5–15 mm at 68% closure. This links the visible fold to the authored lid-to-face transition. [Original and isolated Blender renders](verification/r1-isolation/renders/) · [Camera ray evidence](verification/rim_probe.json) · [Orbital comparison](verification/orbital-comparison.png).

## Reconstruction and measured movement

The implementation uses the same committed motor state and a single scratch morph. Brow fields move both the visible strip and supporting forehead, with distinct weighting along its medial and lateral arc. The cheek fields act over a broad plateau, taper into the lower rim and medial face, and preserve the sampled mouth patch. Scope is geometric deformation. FACS and eyelid research support the direction and separation of the controls, without establishing these mesh-specific amplitudes. [Facial action units](https://pmc.ncbi.nlm.nih.gov/articles/PMC4157835/) · [Eyelid motion study](https://pubmed.ncbi.nlm.nih.gov/1993591/).

| Tested region and direction | R1 median, mm | R2 median, mm |
| --- | ---: | ---: |
| Medial brow lift, inner control | 4.33 | 7.00 |
| Lateral brow lift, outer control | 1.79 | 6.60 |
| Whole brow lowering | 1.89 | 6.15 |
| Whole brow inward travel | 1.75 | 5.46 |
| Cheek upward travel | 2.61 | 5.25 |
| Cheek medial travel during compression | 0.45 | 3.98 |

Independent right and left values matched within 0.001 mm for these medians. The front sweep shows the brow movements directly. The cheek contour changes are subtler, especially straight on, and owner assessment of their visibility and shape remains pending. The full report stores directional P10, median, P90 and coverage across the relevant landmarks, including the whole strips. Hair-visible endpoints and 0/25/50/75/100% images share the same cameras and lighting. [Brow sweep](verification/brow-sweep.png) · [Cheek sweep](verification/cheek-sweep.png) · [Per-case measurements](verification/reconstruction.json).

### Eyelid trial disposition

The bounded trial preserved the donor iris and lash motions and regularized the displaced skin transition on 99 vertices per side. It pinned nearby rim attachments and transported depth along a fitted neutral arc. With the same rebuilt face and unchanged gaze and closure, the left upper-orbit triangle-area P05 improved from 0.516 to 0.539. Eye-rim overlap candidates increased from 174 with the inherited path to 205 with the trial. The fold remained visible in front and three-quarter views. The R1 combined pose measured 165 candidates, so the new facial fields also leave a combined-contact concern even when using the inherited lid path. Triangle candidates are diagnostic and carry no penetration-depth interpretation.

The inherited lid path is the default and the trial is available for comparison only. Four default R2 eye/lid-only cases matched the evaluated UES-2.5 mesh within 0.12 µm. No clearance, closed-seam, lash-attachment or anatomical qualification has been assigned to the experimental path. Further repair warrants a separate orbital rig unit with explicitly bound skin, lash rail and eyeball surfaces, and collision and deformation checks across the lid range. [Default ocular regression](verification/ocular_regression.json) · [Rejected stencil evidence](verification/initial-lid-stencil.json).

## Verification and rollback

Blender independently reopened the Master, tested 20 bilateral control tracks at four active levels, five unseen facial combinations and the exact reported combined target. Exact neutral restored. The 1,371 timed motor, morph and dependency-graph samples took 9.72 ms median and 15.40 ms P95 in the recorded run. Historical replay matched all 337 R6 frames and replayed 294 BP8 clips covering 11,593 frames. The native Lab writes trial verdicts into an isolated directory. [Native results](verification/native.json) · [Historical replay](verification/blender_regression.json) · [Delivery and integrity](verification/delivery.json).

Exit R2 to return to earlier review controls. The previous launcher and recoverable [baseline](baseline/) remain available. Both active Blender assets and all prior owner and regression evidence are protected.
