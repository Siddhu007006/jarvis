# UES-2.6 Facial Anatomy

**Staged for owner review.** The stage adds continuous bilateral brow, periocular, cheek and nasal-bridge articulation on the protected source character. [Owner checklist](OWNER_REVIEW.md) · [UES-2.5 scoped closure](UES-2.5-CLOSURE.md).

## Anatomy and source evidence

Blender 5.3 independently opened the pinned Master and inventoried its 10,038 skin vertices, 15,336 triangles and 51 non-BP7 authored morphs. The observed facial skeleton contains the existing ocular groups and tongue helper. The forehead, nose and mouth region samples are head-weighted. The broader orbital sample includes separately weighted eye patches. The model provides localized brow shapes, broad blink and smile combinations, and archived VRM expression bindings. For example, the surprise-brow donor has 46 materially displaced vertices in the sampled brow band and peaks near 2.97 mm. The smile and alternate wink deltas affect multiple facial regions. The native source audit records morph displacement and weighting by region, including mouth dependencies. [Audit](verification/rig.json).

FACS describes reproducible facial actions. AU1 and AU2 inform the medial and lateral frontalis controls. AU4 informs downward and inward brow pull. AU6 and AU7 inform cheek lift and periocular tightening. The nasal-bridge control approximates the local surface component of AU9. Lateral cheek movement and compression are bounded geometric approximations. Independent nostril motion, detailed forehead wrinkle formation, independent upper/lower eyelid control and full muscle/tissue simulation remain unsupported. [FACS and upper-face action references](https://pmc.ncbi.nlm.nih.gov/articles/PMC3008166/) · [Facial muscle anatomy and actions](https://ncbi.nlm.nih.gov/books/NBK603755/table/article-156219.table0/?report=objectonly).

## Composition and control

The two sides each expose nine normalized controls from zero to one. The controller resolves opposing raises and lowers and bounds overlapping cheek/orbital requests. The stage adds virtual carriers to the existing UES motor snapshot. The carriers have no native bones and no independent pose writer. One Blender scratch morph combines the source lid motion and the facial surface delta. The face field excludes the eyeball groups, fades at the mouth and can be locally limited near active eyelids. The same-pose toggle compares the limiter while holding the committed pose. Existing VRM mappings, expressions, visemes, historical actions and source assets retain their bytes.

The eye, cervical and body objectives share the existing UES command path. The diagnostic timings and angular/shape limits retain their asset-specific scope. Existing anatomical limitations remain open.

## Evidence and limitations

- **Functional and native:** 25 measured Blender cases and 667 headless samples. All 18 isolated side/channel cases reached their targets. Five seeded combinations, facial/ocular coactivation and facial/head/arm coactivation also reached. Neutral reset was exact and the tested inherited asymmetric eyelid mesh matched within 0.12 µm. All six native GUI guides exercised evaluated geometry and immediate trace-bearing verdict writes. [Headless measures](verification/facial.json) · [Native evidence](verification/native.json).
- **Deformation:** Isolated channel peaks ranged from 1.65 to 3.31 mm at maximum input. The tested facial-only and eye-plus-face commands showed zero mouth displacement in the measured patch. The same-pose corrective changed the combined sample by at most 0.57 mm and reduced raw eye-rim candidates from 149 to 145. This sample still had a P05 triangle area ratio near 0.588. Eyelid and rim contacts remain unresolved. [Front, side and three-quarter comparisons](verification/renders/).
- **Cheek contour and attribution:** With identical ocular objectives, the study measured 154 eye-rim triangle candidates with eyes and lids alone, 145 with face added and 36 with face alone. Neutral had 40. Bilateral cheek raise produced positive forward contour displacement, and cheek compression produced negative displacement on the 286 sampled cheek triangles. These are projected contour integrals and candidate surface intersections. Physical cheek volume, penetration depth and continuous clearance remain unqualified. [Geometry study](verification/geometry_study.json).
- **Performance and regression:** The timed Blender evaluation included the motor, morph composition, rig mapping and dependency graph. Median was 13.0 ms and P95 was 22.9 ms. Viewport FPS and collision probe time were outside this interval. The independent replay matched all 337 R6 frames and replayed 294 BP8 clips across 11,593 frames. Earlier defects remain in their original records. [Playback report](verification/blender_regression.json).

## Rollback

Exit the Facial Anatomy Lab to recover earlier review modes. Use the UES-2.5 launcher for its standalone staging workflow. The current Master and owner-saved active Lab remain in place. The [before-state copies](baseline/) and [delivery record](verification/delivery.json) give the recovery paths and SHA-256 checks.
