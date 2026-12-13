# Head and Neck Anatomy Lab owner review

From the repository root in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.4\Open-MovementLab.ps1
```

In the Blender viewport, open **Black Prince → Head and Neck Anatomy Lab → Open Head and Neck Review**. Select a case and choose **Run Guided Sweep**. Slow the sweep under **Movement speed**, or use **Loop**. Disable Loop and wait for **guide complete** before submitting the selected verdict. **Save Owner Verdict** writes immediately and shows **Saved PASS**, **Saved FAIL** or **Saved NOT TESTED**. Reports go to `staging/UES-2.4/owner/` and survive closing Blender. Leave the scratch Blender file unsaved.

| Guided case | Inspect |
| --- | --- |
| Look up and down | Skull pitch, chin and throat compression, and collar clearance in side view |
| Turn left and right | Skull axial rotation, rear hair attachment, and diagonal neck strain |
| Tilt left and right | Continuous side bending and jaw-to-neck contour from front and three-quarter views |
| Neck independent | Lower-neck motion with neutral skull sliders. Compare skin and dressed views |
| Combined cervical motion | Neck twist and compression through intermediate positions. Toggle the experimental corrective in the same pose |
| Change spatial target | Two different point targets. Look for smooth movement and inspect the final aim error |
| Thorax and both arms | Upper spine and shoulders moving with the neck and head, including garment clearance |

The **Head**, **Neck** and **Upper spine** sliders can be combined with **Move to Joint Targets**. **Aim at Target** uses annotated direction sliders and accepts feasible mid-motion changes. **Neutral** resets the pose. **Cancel** finishes the current certified segment and skips remaining segments. Use **Skin** to expose the source neck mesh and **Dressed** for the assembled character. The skin-only view exposes original mesh openings under clothing and hair.

Record what you saw and the view you used. The experimental corrective starts off because its collar overlap measurements worsened. Please note any apparent visual improvement or regression if you try it. The native automated verdicts are stored separately in `verification/native_owner/`. Every owner case is pending before handoff.
