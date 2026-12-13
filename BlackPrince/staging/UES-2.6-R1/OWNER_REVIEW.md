# Facial Range Lab owner review

From the repository root in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.6-R1\Open-MovementLab.ps1
```

Open **Black Prince → Facial Range Lab → Open Facial Range Review**.

1. Set **Apply to** and leave **Peak intensity** at 100% for the strongest supported movement. Set movement speed and intermediate hold time as needed.
2. Run a **Group Sweep**, or select one named control and use **Run Control Sweep**. Each control visits subtle, moderate and strong levels (30%, 62% and 100% of the selected peak). A group holds each control peak briefly. It holds the final peak until you act.
3. At the held peak, use **Compare neutral face** and **Show held face** to compare the same view with eye, lid and head pose held constant. Use **Corrective on/off** to compare the limiter independently. **Reset** returns the whole preview to neutral.
4. Select **PASS**, **FAIL** or **NOT TESTED**, write a note, and click **Save Owner Verdict**. The panel confirms the write and the JSON survives closing Blender. Reports go to `staging/UES-2.6-R1/owner/`.

| Group | Inspect |
| --- | --- |
| Inner and outer brow raise | Compare the inner brow and outer tail. Hide hair to see the brow attachment |
| Brow lowering and inward draw | Check lowering and medial motion separately. Look for local buckling |
| Cheek lift and periocular tightening | View from the side and three-quarter angles. Watch the lower eye rim and lashes |
| Cheek compression, side pull and nasal bridge | Watch both cheek directions and the subtler bridge movement. Inspect the outline |
| Facial, eye and lid coordination | Compare the held face and neutral face at the same lid and gaze state |
| Facial and head coordination | Check that the asymmetric shape follows the head and preserves the lip contour |

The panel shows the selected channel's requested, committed and post-mix values. **Local surface peak** reports peak face-only displacement on each side. The **Neck and shoulders**, **Skin only**, **Solid texture** and **Material preview** controls reproduce the reported surface appearance. Use **Dressed** and **Face close-up** to return to facial inspection.

Use **Apply Level** to add or change the selected facial control while retaining the others. Apply 0% to release just that control.

Owner verdicts are pending. Automated test writes are isolated under `verification/native_owner/`.
