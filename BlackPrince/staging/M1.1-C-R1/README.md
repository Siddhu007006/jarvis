# M1.1-C-R1 · Anatomical pose and contact review

This stage keeps the M1.1-C collision dispatcher and the hash-matched Blender pair. It adds anatomical palm goals, pose constraints, and a surface refinement step in the existing Movement Lab. The owner-approved Arms beside body pose and R6/BP8 playback remain available. The isolated R1 stage is the manual review candidate.

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\M1.1-C-R1\Open-MovementLab.ps1'
```

In **Black Prince → Collision and contact**, choose **Left**, **Right** or **Both** and a movement. **Inspect endpoint** solves and displays the endpoint. **Sweep** moves through the checked approach from the current position. For comparable readings, use **Reset original neutral** between cases. The collision overlay displays the original proxies and the selected target. The front, side, rear, three-quarter and close-up controls aid visual comparison. Elbow to wrist and BP8 modes remain available.

For an anatomical target, adjust **Height offset** or **Around-body offset** and run the selected movement again. **Manual palm and finger directions** lets you set the left-hand reference vectors in scene XYZ and adjust finger curl. The Lab mirrors X for right-hand requests. The vectors describe the direction the palm faces and the direction the fingers extend. **Manual elbow direction** sets the preferred elbow bend plane. Preset targeting, orientation and joint limits still apply. Left and right XYZ remain available for ordinary position-only inspection.

**Both** reaches across the torso one arm at a time. Each wrist reaches the opposite upper chest and the first arm clears the chest before the second starts. In the endpoint view the first arm has already returned. Use **Sweep** to inspect each reach. Penetration probes are deliberately invalid targets. Compare with handling off and on, then switch handling back on for normal review.

## Read the feedback

- **Anatomical contact** means the reported palm faced the fitted exterior and the sampled patch was close to it within the documented bounds. It gives a geometric gap in millimetres. Cloth deformation, sustained pressure and friction are outside the scope of the check.
- **Anatomical reach** gives a reference-aligned position at an anatomical landmark, which may leave a gap. The behind-back pose uses separated resting hands, with no finger interlock.
- **Alternating reach** reports the two independently verified reaches at their respective endpoints.
- **Pose incomplete** gives a checked alternative with an unmet orientation, position or contact criterion. **Unreachable** leaves the body in the previous configuration because the bounded search found no acceptable approach. Unreachable can reflect the current search and rotation limits.
- Owner feedback comes from the real rendered pose and transition. A result without crossing triangles can still look wrong.

The controller binds to the staged stationary torso and clothing. The M1.1-C proxy test and opposing-arm sweep remain active. For anatomy mode, shell sweeps refine the distal/garment tests, and the accepted route must also clear evaluated forearm/hand triangle checks at every stored checkpoint. Proxy spheres and shell probe segments provide bounded inter-checkpoint coverage. These checks do not establish continuous collision for every deformed triangle or guarantee naturalness outside the verified poses. Complex planning can take several seconds.

The [human reference index](verification/references.md) separates the photographed motion cues from the computed model evidence. The [owner checklist](verification/owner_checklist.md) links comparison sheets and records the review procedure. Automated evidence is saved in [anatomical verification](verification/anatomical_verification.json), [previous collision regression](verification/contact_verification.json), [independent reopen](verification/reopen.json) and [native Blender UI](verification/native_anatomy.json).

Shoulder twisting, high-elevation volume loss, garment gaps, and the six M1.1-B deep-elbow cases remain deferred. The active Master and previous stage remain protected. Rollback consists of opening the prior stage or unchanged authoritative files. Exact prior governance contents are preserved in the stage verification folder.

