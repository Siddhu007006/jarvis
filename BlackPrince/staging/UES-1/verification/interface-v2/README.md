# UES-1 guided interface verification

The updated Movement Lab uses the existing motor path for feasibility checks and movement. The preview check shares the submission planner and leaves pose, feedback, and active ownership intact. Tested targets are generated from the current pose, then checked as one request. The physical diagnostic limits and actuator count remain unchanged.

The viewport boundary is a conservative outer sphere based on chain lengths and the existing rotation bounds, with nonparticipating joints held fixed. Reachability inside the sphere still depends on the solver, active constraints, and speed. The viewport overlay is drawn in memory. No collider mesh, shape key, or animation was added.

## Evidence

- [16 UES-1 tests](ue1-tests.txt) include a generated Cartesian target that actually reached for each of the 14 actuators. The simultaneous test first executes the owner's left-hand offset and then verifies both goals from that moved pose.
- [20 UES-0 regression tests](ue0-tests.txt) cover the existing pose authority and publication. [Independently reopened Blender assets](blender_regression.json) cover R6, historical BP8 and continuous-pose parity. Replay agreement preserves the historical qualifications.
- [Native Blender automation](native_lab.json) uses Blender's window event API for hover, press, movement and release on the viewport target. It checks drag rejection with no movement, a reachable combined request, and individual guided case recording. Automated verdicts in `native_owner/` carry no owner approval. [Blender window event API](https://docs.blender.org/api/5.3/bpy.types.Window.html)
- [Final integrity and checks](delivery.json) records the checks performed, exact scope and prior artifact preservation. The first native attempt verified dragging and the first two demos before Blender exited without a final report. The final session trace is recorded separately.
- [Prior owner observations](prior-owner-evidence.md) are distinguished from the updated owner review, which remains pending.

## Reproduction

From the Jarvis repository root:

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$blender = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$python = 'C:/Program Files/Python312/python.exe'
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues1/tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues/tests -v
& .\.venv\Scripts\python.exe -B -m pip check
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues1/verify_blender.py
& $python -B -m BlackPrince.ues1.publication publish
& $python -B -m BlackPrince.ues1.publication open --blender $blender --smoke
git --no-optional-locks -c core.safecrlf=false diff --check
```

The dedicated stage holds the new evidence and retains a byte-exact [interface before-state](../../baseline/interface-v1/) with the previous publication. The original UES-1 evidence stays in its original location. Preserve owner reports before any later update.
