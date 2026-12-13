# Facial Reconstruction Lab owner review

From the repository root in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.6-R2\Open-MovementLab.ps1
```

Open **Black Prince → Facial Reconstruction Lab → Open Facial Correction Review**. Set **Apply to** to Left, Right or Both. Use **Run Correction Guide**, or choose a named control and select **Isolate Selected Control**. The guides run from neutral through 25%, 50%, 75% and 100% of the selected peak. The final pose stays held. Use movement speed, pause, and the intermediate hold time when inspecting transitions.

| Guide | What to inspect |
| --- | --- |
| Inner and outer brow raise | Compare the inner brow heads and outer tails, with and without hair |
| Brow lowering | Watch the strip and skin below it from the front and quarter views |
| Inward brow draw | Look for medial movement across the strip, including the spacing at the bridge |
| Cheek lifting | Watch the lower orbital margin and broad cheek contour |
| Cheek compression | Check how the silhouette moves inward from front, side and quarter views |
| Periocular tightening | Inspect rim and lash support with the closure control at zero |
| Independent eyelid closure | Choose either side and compare equal strengths, then inspect the closed seam |
| Facial, eye and eyelid coordination | The original reported endpoint uses 68% left and 28% right lid commands. Inspect the remaining upper-lid fold |
| Face and head coordination | Hold the asymmetric face while changing the neck and head |

Use **Front**, **Side**, **Quarter**, **Hide hair** and **Show wire** for inspection. At a held pose, **Compare neutral face** suppresses the facial action layer and keeps the eye, lid and skeletal objectives. **Try experimental lid path** compares the localized lid trial at that same pose. The inherited path is the default. The experimental path still shows the fold and is a diagnostic view.

Select a verdict, add the observed defect and view, and choose **Save Owner Verdict**. The panel confirms each save immediately. The JSON carries the publication and completed command trace and survives closing Blender. Automated verdicts are isolated from owner files. All R2 owner verdicts are pending.
