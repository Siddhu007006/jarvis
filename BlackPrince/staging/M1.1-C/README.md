# M1.1-C · Black Prince collision and contact review

M1.1-C adds a collision-aware wrist-target controller to the Movement Lab. It uses the hash-verified M1.1-B character pair with the original accepted R6 animation, shoulder data, materials and garment. The B Lab recovered for this stage is the verified `.blend1` copy. The separate owner-saved B Lab remains preserved. The active Master and Lab retain their prior files. Promotion and M1.1-D require owner approval.

## Open the staged Movement Lab

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\M1.1-C\Open-MovementLab.ps1'
```

The launcher checks both asset hashes and opens the **Black Prince** sidebar in Blender 5.3. Choose **Collision and contact**, then **Left**, **Right** or **Both**. Pick a movement and click **Sweep** or **Inspect endpoint**. Use **Pause / resume** for intermediate poses and the view buttons for inspection. To enter a new target, edit the selected wrist's XYZ coordinates in metres and click **Move to XYZ**. To position it in the viewport, enable the collision overlay, select a target sphere, move it with Blender's **G** tool, then click **Use target markers**. **Reset original neutral** restores the R6 frame-one binding. The Elbow to wrist and BP8 modes remain available.

Use **Collision handling** to compare a guarded move against the unguarded solve. Toggling starts again from the same clear stance so the comparison never continues from a penetrating pose. The blocked-sweep readout describes the rejected path. The contact readout describes the accepted body's collision proxy and its estimated gap. The wrist error shows how far the endpoint differs from the requested position.

Use the [owner checklist](verification/owner_checklist.md) and record a verdict and observation for each selected movement and side in the sidebar. The owner results are saved separately in `verification/owner/contact_manual.json` and bound to the staged Lab hash.

## Controller

- `collision.py` implements continuous swept sphere tests against convex body and garment sections, plus moving sphere-pair tests in relative coordinates. The query reports side and surface, contact point, normal, time fraction and estimated proxy penetration.
- `contact_motion.py` constructs pelvis, hip, rear, waist, abdomen, chest, shoulder, skirt and bodice sections from the evaluated weighted meshes. The controller accepts the existing body `Command.wrist_targets` and reuses the B distal articulation on the approved rig. It checks bounded elbow-plane alternatives, clearance waypoints and staggered bilateral movement. If a target remains blocked, the result is the best checked alternative with a target error. Joint-arc playback eases through waypoints. It never changes the garment to hide a crossing.
- `collision_lab.py` binds the controller, target markers, collision visualization, sweeps, inspection views and independently stored owner results to the existing Movement Lab. No new dependencies are required to launch the Lab.

## Verified scope and limitations

The swept tests certify the collision proxy shapes. Separately, the Blender check tests sampled triangles of the evaluated forearms and hands against torso, garment and the opposite distal limb. The replay regression covers the saved legacy animation without applying the collision planner to it. The historical BP8 qualification limitations still apply.

The contact preview uses stationary torso and garment poses and open hands. It approximates surface touch with a measured proxy gap, and the real surface can still appear separated. Symmetric across-torso targets may return a safe partial route. The current rear detour can lift the elbows before placing the hands behind the body, and close-up renders show the deferred shoulder appearance at some reaches. Cloth dynamics, friction, accurate palm pressure and arbitrary posture collision are outside this review. The rejected M1.1-A shoulder implementation remains separate. The six deep-elbow compression cases from B remain deferred.

Evidence includes [contact verification](verification/contact_verification.json), [independent R6/BP8 reopen](verification/reopen.json), [native Blender UI exercise](verification/native_contact.json), [raw and guarded renders](verification/guard_comparison.png), and [review poses](verification/movement_review.png). Owner visual verification is pending.

## Reproduce automated evidence

Use Blender 5.3 with `--disable-autoexec --python-exit-code 9`. To repeat the saved-asset regressions, run `verification/reopen.py` in background Blender. For collision checks and renders, open the staged Lab in background Blender and run `verification/verify_contact.py` or `verification/render_contact.py` via `--python`. For native UI verification, open the staged Lab in visible Blender, pass `--python movement_lab/open_lab.py`, then `--python verification/native_review.py`. Each command writes its own evidence in this stage. The native UI script uses a separate scratch verdict file.

Rollback before promotion consists of opening the unchanged active Black Prince assets instead of this stage and restoring the three governance files from the before-state copies if the handoff itself is withdrawn. Retain the staged models and review evidence for recovery.

