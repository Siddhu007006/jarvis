# UES-2.0 verification and rollback

## Reproduction

Commands ran from the Jarvis root in the existing Windows project environment. No package installation was required.

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$blender = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$python = 'C:/Program Files/Python312/python.exe'
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues2/tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues1/tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues/tests -v
& .\.venv\Scripts\python.exe -B -m pip check
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues2/inventory.py
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues2/replay.py
& $python -B -m BlackPrince.ues2.publication publish
& $python -B -m BlackPrince.ues2.publication open --smoke
& .\.venv\Scripts\python.exe -B -m BlackPrince.ues2.benchmark
git --no-optional-locks -c core.safecrlf=false diff --check
```

A second Blender inventory produced the same SHA-256. R6 comparisons evaluated the rig and mesh on **337 frames** in each of two independently reopened scratch copies. BP8 replay covered **294 clips and 11,593 frames**. Historical failure qualifications remain in their original evidence. The first native launch exposed Blender's strict operator-poll signature. The final disposable build passed after the scope guard was corrected. The native witness also exercises the optional corrective toggled on a settled wrist before restoring the original binding. [Initial native attempt](native_initial_failure.txt) · [Final native report](native.json) · [Regression](blender_regression.json)

## Measurements and scope

The Windows portable benchmark compiled **25 generated objectives** at **0.64 ms P95**. UES-1 motor stepping plus anatomical feedback took **5.08 ms P95** over **507 ticks**. A sampled active process used **35.9 MB working set and 24.0 MB private bytes**. This was a deterministic unpaced 30 Hz simulation without Blender or Jarvis. The Blender report includes actual local skin diagnostic timing. The slower orthographic surface comparison runs only on request, outside normal pose ticks. The Lab uses a bounded tick and avoids full-mesh diagnostics when idle. [Raw benchmark](benchmark.json)

The experimental profiles cover the bilateral wrists, bilateral ankles and one coupled cervical chart. Native Blender verified measured motion, view switching, a diagnostic plane refusal, skin metric capture, restored visibility, and scratch corrective removal. Clinical axes, range, deformation quality and real-world collision remain unqualified. Open patches have no reliable enclosed volume, and calibrated seam pairs are future authoring inputs. [Native screenshot](witness.png) · [Inventory and framework](../FRAMEWORK.md)

The formal UES-1 closeout preserves corrected and prior owner verdict files. UES-2.0 owner manual verification has not been performed. [Owner handoff](../README.md)

## Rollback

Use the untouched UES-1 launcher and publication. The active Master and active Lab require no restoration. The UES-2.0 stage includes exact before-copies of the modified governance documents and a hash manifest for protected assets and evidence. Roll back only the applicable UES-2.0 changes when authorized. Preserve the separate owner-approved UES-1 closure and any subsequent unrelated changes. [Before state](../baseline/) · [Final integrity](delivery.json)
