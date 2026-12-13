# Facial Anatomy Lab owner review

From the repository root in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.6\Open-MovementLab.ps1
```

In Blender, open **Black Prince → Facial Anatomy Lab → Open Facial Anatomy Review**. Select a case and choose **Run Guided Sweep**. The **Movement speed**, **Pause**, **Resume** and **Loop guide** controls let you inspect each transition. Turn Loop off and wait for **Guide complete** before saving the verdict. **Save Owner Verdict** writes the trace and note immediately to `staging/UES-2.6/owner/` and displays **Saved PASS**, **Saved FAIL** or **Saved NOT TESTED**. Ordinary model saves are unnecessary for verdict persistence.

| Guided case | What to inspect |
| --- | --- |
| Inner and outer brow raise | Compare the inner brow lift and outer tail lift. Temporarily hide hair if it covers the brow |
| Lower and draw brows inward | Watch the medial pull and how the surrounding skin moves |
| Cheek raise and periocular tightening | Look for lower-eye tension, cheek lift and clean onset and release |
| Cheek compression and nasal bridge | Watch left/right asymmetry, cheek contour and the transition at the nose |
| Face with gaze and eyelids | Compare the lashes, eye rim and cheek using the same-pose corrective toggle |
| Face with head and neck | Check that the asymmetric facial shape follows the moving head and the lip line remains stable relative to the head |

Use **Front**, **Side**, and **Quarter** to inspect close-ups. Use **Apply to** and **Apply Facial Controls** for new left, right or bilateral combinations. **Apply Coordinated Targets** uses the eye, lid and neck sliders with the same facial request. **Neutral** clears the pose. The cheek and nasal controls use subtle ranges. Check the side and three-quarter contours along with the peak local travel display.

All owner verdicts are pending. Automated native writes are separate under `verification/native_owner/`.
