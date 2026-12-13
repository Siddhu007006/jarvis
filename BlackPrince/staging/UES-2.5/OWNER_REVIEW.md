# Eye and Eyelid Anatomy Lab owner review

From the repository root in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.5\Open-MovementLab.ps1
```

Open **Black Prince → Eye and Eyelid Anatomy Lab → Open Eye and Eyelid Review**. Select a guided case, set **Movement speed**, and click **Run Guided Review**. Use **Pause**, **Resume** and **Loop guide** to inspect intermediate positions. Turn Loop off and wait for **Guide complete** before choosing a verdict. **Save Owner Verdict** writes immediately and confirms the result in the panel. The notes and verdict survive closing Blender. Review files go to `staging/UES-2.5/owner/`. The changes in the disposable Blender file need no save.

| Case | What to inspect |
| --- | --- |
| Left eye independent | Pupil direction while the right eye holds |
| Right eye independent | Pupil direction while the left eye holds |
| Coordinated gaze | Horizontal, vertical and diagonal gaze from Front and Quarter |
| Near and far convergence | Larger inward turn at the near target |
| Partial and full closure | Eyelash motion and any visible slit at closure |
| Left and right closure | Opposite eye remains open |
| Eyes and lids together | Downward gaze, lid follow and reopening |
| Moving target tracking | Direction marker and gaze during the three-waypoint pursuit |
| Head and neck tracking | Fixed gaze while the head moves, then coordinated tracking with a moving target |

The direct controls are **Move Eyes and Lids**, **Track Target**, and **Move Head and Neck**. The target uses turn, elevation and distance sliders. Its cyan direction marker is drawn close to the face and raised above the eyes to preserve the view. The distances and fixation error refer to the actual rig-space point. Use **Neutral** between unrelated experiments. Report visible pupils, lid gaps, skin distortion, lashes, eye crossing or apparent protrusion with the viewing angle.

All owner results are pending at handoff. The simulated verdicts from native verification live under `verification/native_owner/`.
