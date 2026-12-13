# Black Prince BP8 Movement Lab

**Readiness verdict: broad dynamic upper-limb control is not qualified.** The diagnostic assets were built and exercised against the approved owner-side R6 file. Automated results cover 294 movement clips. Owner visual judgments start as **NOT TESTED** and are recorded separately. A case is qualified only when the automated and owner results are both PASS.

## Open the lab

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BP8_20261207T083525389Z\Open-MovementLab.ps1'
```

The launcher opens the standalone master in Blender 5.3 and registers the sidebar for that process. In **Black Prince** in the 3D View sidebar, choose a side, category and movement, then select **Play** or **Peak**. **Joint controls** switches to bounded live controls. Use **Reset neutral** to return both sides to the relaxed lab posture. Owner results can include the current frame, current joint values in live mode, and a written observation. Save them with **Save owner result**. The native smoke test uses an isolated directory.

`BlackPrince_MovementLab.zip` is the install-from-disk add-on package. Keep `clips.json`, the reports and the diagnostic model in the same output directory. The eight `BP8_01_…` through `BP8_08_…` previews are standalone chapter files with their own playback ranges. All 294 bounded clips are available through the sidebar and indexed by timeline markers. `BlackPrince_BP8_Overview.mp4` is a 32-second overview of sixteen clips and can be viewed outside Blender.

## Automated results

| Section | PASS | FAIL | APPROXIMATED | UNSUPPORTED |
| --- | ---: | ---: | ---: | ---: |
| Shoulder and upper arm | 8 | 17 | 15 | 0 |
| Elbow and forearm | 0 | 14 | 12 | 0 |
| Wrist | 0 | 18 | 0 | 0 |
| Left finger articulation | 0 | 51 | 0 | 1 |
| Right finger articulation | 0 | 51 | 0 | 1 |
| Functional gestures | 2 | 64 | 0 | 0 |
| Coordinated bilateral | 0 | 18 | 2 | 0 |
| Combined stress | 0 | 20 | 0 | 0 |
| Total | 10 | 253 | 29 | 2 |

These verdicts apply to the complete tested pose, including the supporting arm. An isolated joint can move correctly and still fail the full-pose test because of the support posture. For example, left index PIP flexion at BP8 frame 3783 has no severe edge in the focal finger region but fails the whole-pose check near the upper-arm helper's elbow boundary. See `focal_joint_checks.json` for the narrower result.

The overhead left reach at frame 399 produced a 15.6 mm sampled arm-to-head intrusion. Left thumb-to-index missed by 21.4 mm at frame 5383. The two-hand heart trial has arms crossing near the face rather than fingertips making a heart. The original authored clap still achieved its 1.09 mm sampled palm gap on replay. The broader BP8 elbow strain gate still flags the approved choreography. The result does not replace the owner’s acceptance of R6.

Scene poses were evaluated at all 11,593 integer frames, including 20 deterministic mixed cases. Reopening the eight chapter files reproduced the saved quaternion and corrective channels frame for frame. The original R6 actions reproduced every evaluated mesh and bone pose at all 337 original frames. All 294 diagnostic clips returned to their starting skin and garment geometry within 0.51 µm. Peak bone-length deviation was 0.14 µm. File-format hashes are in `source_integrity.json` and `reopened_assets.json`.

## Anatomical capability

| Region | Existing control | Limitations |
| --- | --- | --- |
| Clavicle and shoulder | `shoulder_L/R` and `arm_Upper_L/R`; bounded elevation, protraction, elevation plane and axial rotation | Scapulothoracic motion is approximated by coordinated clavicle rotation. There is no independent scapular glide control. |
| Elbow and forearm | `arm_Lower_L/R`; anatomical hinge plus local longitudinal rotation | Both sides have a weighted lower-arm helper. No native twist distribution constraint or weighted arm IK exists. The proportional helper recipe is an explicitly approximated diagnostic mode. |
| Wrist | `hand_L/R` with flexion and radial/ulnar axes inferred from the palm plane | Forearm twist is applied on the forearm. Wrist controls are two-axis. |
| Fingers | 30 mapped and deform-weighted finger bones with left/right chains | MCP spread and flexion are available. PIP and DIP controls use flexion and straightening only. No side-bending or axial hinge control was authored. |
| Thumb | Three mapped bones per side, with CMC roll, spread and flexion plus MCP and IP flexion | Opposition is a coordinated approximation. Contact and grasp outcomes remain separate tests. |
| Palm | Thumb metacarpal and articulated digital MCPs | No independent non-thumb metacarpal articulation. MCP-based cupping is the approximation. |
| Correctives | Preserved R6 armhole basis and original keyed shapes | Novel and manual poses evaluate armhole weights from the live seam and pose. The existing authored timeline values are used for exact R6 replay only. Arbitrary novel poses can still exceed the corrective envelope. |

The conservative control bounds use active upper-limb and digit measurements as references. They are test ranges for this rig and are not individual medical measurements. [Aizawa et al., active shoulder, elbow and wrist motion](https://pubmed.ncbi.nlm.nih.gov/23826904/) · [CDC joint range of motion study](https://archive.cdc.gov/www_cdc_gov/ncbddd/jointrom/index_1704899060.html) · [Normal active finger range of motion](https://pmc.ncbi.nlm.nih.gov/articles/PMC11436331/) · [Digit interaction study](https://pmc.ncbi.nlm.nih.gov/articles/PMC5167409/) · [Thumb opposition kinematics](https://pmc.ncbi.nlm.nih.gov/articles/PMC3708711/)

## Evidence

- `readiness_matrix.json` and `readiness_matrix.csv` list each movement, tested side, result, and witness frame. The lab refreshes the JSON when an owner record is saved.
- `endpoint_renders` has 294 rendered movement endpoints. `failure_closeups` has a separately focused image for all 253 failures. `witness_renders` adds alternate views for selected cases. `exact_failure_witnesses.json` localizes sampled mesh defects to a frame, bone or named pad pair.
- `frame_audit.jsonl`, `automated_qualification.json`, `compound_contacts.json`, `authored_pad_contact.json` and `neutral_returns.json` contain the technical observations.
- `movement_lab_native_smoke.json` and `movement_lab_native.png` record the packaged sidebar operating in a native Blender 5.3 window. The GUI smoke includes preset playback, speed choices, frame stepping, viewing controls, separate left/right adjustments, live seam activation, reset and test annotation.
- `rig_discovery.json` records the exact bone hierarchy, local rest transforms, actual constraint lists, binding coverage and source-to-historical comparison. The current approved file had a distinct container hash from the earlier R6 save. Bind data, geometry, weight data, original morphs, actions and evaluated original playback agreed.

The mesh probes use dominant-triangle partitions, sampled nearest-normal depth and measured pad proximity. They cannot certify continuous between-frame contact, garment drape, grasp forces or physical feasibility. PASS is an automated result. It does not imply owner approval. A failed recipe or support posture does not prove the isolated anatomical action is impossible.
