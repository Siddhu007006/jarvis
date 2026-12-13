# UES-1 scoped closure record

**Disposition: Formally closed within the owner-approved diagnostic scope.** The owner marked all seven corrected guided cases PASS with **Slow demo off**. The file contains nine PASS entries covering seven distinct cases because reset was run three times. It contains no free-text notes. These are whole-case owner verdicts. Individual events below describe the guided execution recorded by the Lab.

## Owner-verified scope

| Guided case | Owner verdict | Recorded execution covered by that verdict |
| --- | --- | --- |
| Single target | PASS | The generated left-hand target reached. |
| Simultaneous targets | PASS | The generated left-hand and right-foot targets reached in one command. |
| Live retargeting | PASS | The generated left-hand goal changed during execution, reversed the movement and reached the updated target. |
| Local joint actuation | PASS | The guided left upper-arm rotation reached. The recorded starting angular error was 5.5°. |
| Pause, resume and cancel | PASS | The guided left upper-arm movement paused, held, resumed and ended with the motor reporting cancelled. |
| Physical constraint | PASS | The guided left-hand probe was refused at the diagnostic barrier, then reached the permitted plane. |
| Reset | PASS on three runs | The guided left upper arm moved away from bind and the reset returned the Lab to idle. |

The earlier owner observations of the Auto demo, manual left-hand coordinates and unreachable-target rejection remain in their original record. The manually entered pair was rejected in that earlier review. The corrected simultaneous PASS covers the generated pair shown above. [Earlier owner observations](verification/interface-v2/prior-owner-evidence.md)

## Owner verification still open

- **Actual mouse dragging remains unverified.** The native smoke used simulated mouse events in Blender. The owner’s guided retarget PASS covers the generated reversal.
- **Independent manual controls remain unverified on the corrected Lab.** The saved session has no standalone verdicts for hand-entered target updates, **Use Verified Target**, individual joint and axis selection, speed changes, the **Pause**, **Resume**, **Cancel**, **Stop Demo**, and **Reset at rest** buttons, or independent camera and overlay controls. The guided state transitions above were driven by the demo.
- **Corrected Slow demo playback remains unverified by the owner.** It was exercised by the separate native capture. The earlier slow owner session recorded the visibility failure.
- Owner acceptance is limited to the listed probes, joints, demonstrations and conditions. It does not extend to the other diagnostic actuators, anatomical limits or deformation, self-collision, clothing collision, balance, physical forces, or desktop runtime integration. Existing shoulder, elbow and garment limitations remain recorded.

## Evidence identity

| Record | SHA-256 |
| --- | --- |
| [Corrected owner session](owner/ues1-413f0992c456455f8839af4108935369.json) | `2d7af55ab5ac56645cf3c17c7b79d55f7e76c3c924bad1af24178005cb579329` |
| [Prior owner session](owner/ues1-32c090d69cd948bbbda0c2e537a7b9e0.json) | `a2dbd5d20027c22d21d3e81f2684f893605cfc4adc327b421a99ea942753d05e` |
| [Corrected publication](publication.json) | `79a40f14f2ad1b7e38bd873d5581003929b9e601535339b85f3d651d68089874` |
| Master | `bdb655639f4514927a978b94711f48c469ff0434c6cd743868a4ea064b5bda74` |

The owner report schema stores the Master hash. It has no publication hash field. The corrected session is matched using the Master hash and the corrected trace signatures, including **Mid-motion pose before reversal**, **Reset to bind**, and the default left upper-arm actuation. The earlier session retains all nine FAIL entries across seven cases, with Slow demo on.

The published assets and source hashes matched the corrected verification package. That package records 36 unit tests, 46 native Blender checks, visible playback of all seven cases, exact replay of 337 R6 frames in each of two reopened copies, and replay of 294 historic BP8 clips. These automated results remain separate from the owner verdicts. [Corrected verification evidence](verification/visual-review/README.md)

Only closure documentation and the phase registry were updated for this review. The owner explicitly approved formal closure of this diagnostic scope and authorized UES-2.0. Both verdict files and the authoritative assets are preserved. This closure carries no asset promotion or authorization for UES-2.1.
