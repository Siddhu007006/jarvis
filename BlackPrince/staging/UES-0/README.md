# UES-0 owner review

Open the existing Movement Lab with the UES-0 inspection panel. The launcher verifies the publication and uses a disposable Blender copy. Owner observations are saved separately in `staging/UES-0/owner/`. Save, close, and reopen safely through this launcher. Keep the authoritative files closed during review.

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\UES-0\Open-MovementLab.ps1'
```

1. If Blender opens Quick Setup, choose **Continue** and dismiss the splash. In the 3D viewport, press **N** if the sidebar is hidden, then choose **Black Prince → UES-0 Whole-body Inspection**.
2. Choose a body region and a canonical joint. The panel shows its actual Blender bone, classification, length and actuation status. Use **Focus selected segment** to inspect the region. Orbit the normal viewport for front, side, rear or three-quarter inspection.
3. Select **Enable UES preview** to give UES ownership of the pose. For a supported joint choose **Local axis**, enter a small angle such as 6°, and select **Apply local rotation**. Compare the movement with the selected joint and the live pose revision, rig-space position and local quaternion. The angle is a diagnostic excursion from bind.
4. Use **Reset to bind pose** between tests. Use **Exit UES preview** for the original BP8 and R6 tools. The legacy panel provides the existing views and playback controls.
5. Select **PASS**, **FAIL** or **NOT TESTED** and **Save owner observation** for each tested joint. Include the axis and angle, visible defect or scope in the note. Unit and regression evidence stays separate from owner observations.

The active Lab has an owner-saved revision that differs from the pinned BP8 input. This launcher opens the hash-pinned Lab archive plus the authoritative Master in a disposable session. Your existing Lab file stays where it is. The archive retains the legacy movement controls and automated results. Any prior manual observation files remain in their original locations.

## Review materials

- [Owner checklist](verification/owner_checklist.md) and [blank owner report](verification/owner_review_template.json).
- [Independent Blender replay and FK evidence](verification/blender_verification.json) and [native application smoke](verification/native_ues0.json).
- [Technology evaluation](verification/technology.md) and [architecture](../../UNIVERSAL_EMBODIMENT_SYSTEM.md).

The owner gate is pending. UES-0 leaves the shoulder, elbow, garment, and historical BP8 limitations in place. It adds no production Jarvis connection, new gesture assets, multi-link motor solver, physical contact, dynamics or natural idle. The single-joint preview is available for foundation review.

