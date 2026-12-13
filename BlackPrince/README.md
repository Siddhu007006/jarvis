# Black Prince consolidated foundation

**Owner review pending.** There are two active Blender files.

| File | Purpose |
| --- | --- |
| `BlackPrince_Master.blend` | Cumulative full-character rig from the R6 hash-identical `BlackPrince_hands_test_2.blend`, with its original approved 337-frame action and shape-key playback. Two dormant legacy diagnostics were archived. |
| `BlackPrince_MovementLab.blend` | Byte-identical copy of the BP8 animation master recovered as `BlackPrince_hands_test_1.blend`. The updated sidebar adds a body-region selector and fit-for-region views. |

The older `edit_tested_models/BlackPrince_Master.blend` has the same 166 bone names but older geometry, weights, 16 pose-bone constraints, no saved actions and no R6 shoulder morphs. Blender reports four lower-limb dependency cycles in that source. This consolidation favored the R6 character for compatible corrections and provenance. No rendering speed, memory reduction or VRM runtime qualification was measured.

## Owner handoff

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\Open-MovementLab.ps1'
```

In the **Black Prince** sidebar select **Arms and hands**, then choose **Bilateral**, **Left** or **Right**, a category, and a movement. Use **Play** and **Peak** for the animated test, or **Joint controls** to adjust it directly. **Hand close-up**, **Region close-up** and the standard views help check contour and contact. Use **Reset neutral** to reset both arms. Mark **PASS**, **FAIL** or **NOT TESTED**, add a note, then select **Save owner result**. Records include frame and live control values and stay outside the Blender files. Another body-region selection currently opens inspection controls. Head/neck design is outside the consolidation.

Start owner review with overhead shoulder posture, Alternating waves, Chest-level clap, Prayer and Absolute Cinema. Check both shoulder contours and elbows, clap height and palm contact, then test hands independently. The 294-entry checklist is `verification/owner/readiness_matrix.json`. Saved owner results are in `verification/owner/manual_verification.json`. The Master retains all authored markers for exact R6 playback.

## Evidence and limits

- `verification/consolidation_regression.json` records the fresh reopen, exact 337-frame playback comparison, 11,593-frame BP8 channel replay and both action libraries.
- `verification/master_review/overview.jpg` shows fresh views of six authored poses from the consolidated Master. `verification/movement_lab_native_smoke.json` records 47 successful checks in native Blender. `verification/stage_regression.json` records a clean staged update.
- `verification/source_comparison.md` summarizes the source audit. Detailed Blender inventories include constraint, bind, geometry, weights, morph, materials, texture, action and NLA data.
- `verification/historical/R6/` preserves the accepted shoulder evidence. `verification/historical/BP8/` has the prior results, visual witnesses and overview. BP8 historical technical verdicts are **10 PASS, 253 FAIL, 29 APPROXIMATED, 2 UNSUPPORTED**. The file hash ties these prior technical results to the recovered Lab. They do not constitute owner review of BP8. Body-region selector entries without controllers are inspection only.
- `backups/source_manifest.json` pins the three original files and four recoverable legacy textures. Originals remain in `edit_tested_models/`. No source has been overwritten or deleted.
- `capabilities/body_regions.json` and `capabilities/phases.json` describe the whole character and current gate. The update and promotion procedure is in `DEVELOPMENT.md`.
