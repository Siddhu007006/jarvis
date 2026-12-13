# Three-source Blender audit

Each of the three original files in `edit_tested_models/` was independently opened in Blender 5.3 with file auto-execution disabled. Historical documentation was used as evidence. No older character model outside the three supplied Blender files was used as input.

| Observation | Original `BlackPrince_Master.blend` | `hands_test_2` | `hands_test_1` |
| --- | --- | --- | --- |
| Identified file | Earlier source | Owner-approved BP7 R6, identical SHA-256 | BP8 Master, identical SHA-256 |
| Bones and VRM | 166 bone names. Older rest data, weighting and constraints | 166 bones, 53 VRM1 and 53 VRM0 mappings; all 30 VRM1 digit mappings are present and skin-weighted | Same as hands_test_2 |
| Character vertices | 26,339 | 35,557 | 35,557, plus diagnostic fixtures |
| Body shape keys (includes Basis) | 52 | 95 | 95 |
| Body corrective keys | No BP7/R6 keys | 35 BP7 keyed correctives and eight localized R6 armhole morphs | Same coordinates, limits and relative keys, with separate BP8 action binding |
| VRM1 expression entries with bindings | 6 | 30 | 30 |
| Pose-bone constraints | 16; four dependency cycles reported by Blender | Zero | Zero |
| Original textures | Four recovered external texture files and two unresolved references | Four packed images | Same four packed payload hashes |
| Main timeline | 250 frames, no animation actions | 337 frames, 23 markers, five actions | 11,593 frames, 294 movements; ten actions including the same five R6 actions |
| NLA | No strips | No strips | No strips |

Both hand files have the same vertex and face topology, bind coordinates and UVs, material bindings and node-graph summaries, skin weights, deform bone rest transforms, VRM metadata captured by the audit, facial shapes/visemes, modifier stack and driver records. They differ in diagnostic scene content and active rig/body shape animation, not in the shared character data. Hair, garment and ribbon chains deform by skeletal skinning. No configured spring/collider groups or cloth simulation were found in the chosen source.

The older original has distinct topology, edit history, rig rest data, manual IK/copy constraints, materials and earlier expression wiring. Its source and recoverable external textures are backed up as-is. The missing `skinmat.png` and historical `D:/blender/dritte/dritte.blend` reference were unresolved before consolidation. The original’s vertex weights and constraints were not transferred because the rig and topology differ, and Blender reported cyclic dependency evaluation. The successful R6 playback comparisons preserve whatever lower-body and unrelated corrections are present in the approved R6 source. This is not a fresh locomotion qualification.

The verified authored playback uses the `BP7 Upper Limb Motion` object slot plus both `bodyAction` slots. Four object channels in `bodyAction` still refer to two pairs of removed BP4 modifier paths, already inert in R6. They are preserved and explicitly listed in the verification JSON. The body shape-key slot and armature curves bind. The legacy diagnostics keep original slots and curve hashes and do not enter the active Master.

The audit compares asset contents and replay. It does not establish RAM use, render-time improvements, VRM runtime compatibility or owner acceptance of new dynamic motions.
