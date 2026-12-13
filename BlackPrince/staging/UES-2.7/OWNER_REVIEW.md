# UES-2.7 owner review

Run this in PowerShell from the Jarvis root.

```powershell
& "C:\Program Files\Python312\python.exe" -B -m BlackPrince.oral27.publication open
```

In Blender, open **Black Prince → UES-2.7 Oral Anatomy Lab → Open Oral Anatomy Lab**. Select a guide and click **Run Guide**. Each target holds briefly and the final pose stays visible. Adjust **Intensity** and **Movement speed** before running. Use **Front**, **Side**, **Quarter** and **Cavity** to inspect the mouth. **Hide Hair** can expose the full profile. **Compare Neutral Mouth** switches off oral deformation at the exact held head, eye and facial pose. **Move Selected Control** isolates a single target, and **Combined controls** exposes all targets. **Reset** restores the preview neutral.

| Guide | Check |
| --- | --- |
| Jaw opening and closure | The lower jaw and teeth move together. Upper teeth stay with the skull. Look for gaps at closure and creases below the lower lip. |
| Jaw glide and lateral movement | Compare forward, back, left and right. Look for disconnected contour or sliding teeth. |
| Independent lips | Upper lift and lower drop should act independently. Inspect the opposite lip and side view. |
| Lip rounding and stretch | Compare shape, lip depth and width. Check that the corners stay attached. |
| Independent mouth corners | Compare left and right without a matching lift on the opposite side. |
| Tongue inside and beyond the lips | Use **Cavity** and **Quarter**. Check that the visible tongue passes through the mouth opening and look for lip or teeth overlap. |
| Combined speech shapes | Inspect how open, spread and rounded configurations transition. |
| Oral, facial and ocular control | Watch the mouth, brows, cheeks and eyes move in the same guide. |
| Oral movement with head and neck | Check mouth alignment, the underside of the jaw, the collar and chin during head movement. |

Choose **PASS**, **FAIL** or **NOT TESTED**, add a short observation if helpful, and click **Save Owner Verdict**. The panel confirms the save immediately. The review file is written to this stage's `owner` directory and associates each completed guide with its own trace and publication hash. You can close Blender without saving the .blend file. The automated records in `verification/native_owner` are separate. Owner verdicts are currently **NOT TESTED**.
