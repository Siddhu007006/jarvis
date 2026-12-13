# UES-1 engineering evidence

## What was verified

- The UES-0 command, mapping, authority and publication passed the 20 existing portable tests. The 11 new tests exercise multi-region goals, body-relative frames, preferred posture, changing tasks, different speeds, certified swept clearance, contact, cancellation, owner conflicts and deterministic reset. [UES-0 results](ues0-regression.txt) · [UES-1 results](focused.txt)
- Independent native Blender checks compared 337 R6 frames in each of two reopened assets and replayed 294 BP8 clips with 11,593 frames. It additionally compared generated continuous poses against Blender over all 166 bones. [Blender evidence](blender_regression.json)
- The native application smoke opens an independent disposable copy, exercises both control panels and saves an external observation. Its live-edit test uses the same Blender RNA fields bound to the viewport handles. Actual mouse interaction and visual acceptance are part of owner review. [Native session](native_lab.json)
- The initial integration runs found that R6 replay required the existing approved-action binding call and that the real panel needed an explicit `Move` import. The native harness also exposed Blender's RNA array indexing and Windows path casing behavior. The final launch uses file identity to match its scratch session. [Initial panel failure](native_initial_failure.json) · [RNA harness failure](native_rna_harness_failure.json)
- The project dependency check passed. The original authoring files, Blender assets, protected evidence, production Jarvis modules and its settings were preserved. [Delivery integrity](delivery.json)

## Portable benchmark

CPython 3.12.10, NumPy 2.5.5 and Windows 11 build 26300. The 30 generated arm and leg plans took **12.75 ms P95** to prepare. **614** simulated 30 Hz control ticks took **4.95 ms P95**. No plan was rejected in this feasible workload. The maximum endpoint residuals were **0.31 mm** and **0.25°**. The unpaced batch consumed **2.25 s process CPU time** over **2.60 s wall time**.

Working set and private bytes were **35.3 MB / 23.3 MB** after imports, **36.1 MB / 57.0 MB** in the sampled active workload and **39.1 MB / 57.4 MB** after bind reset. Four threads were observed in the sampled loop and seven after reset. These are whole-process snapshots. This benchmark does not include Qt, GPU, Blender deformation, physical simulation, frame pacing or Jarvis. [Raw portable benchmark](portable_benchmark.json)

## Runtime transport and Qt shutdown

A separate native Qt diagnostic displayed the existing development VRM and applied a generated head delta to its bound scene node. The rotation property round-tripped within `1.2e-7` in each run. Twelve existing morph targets bound. The runs exercised transport only. The canonical Black Prince asset still needs a per-bone VRM basis calibration and evaluation of its skinning, expressions and correctives. Blender drivers and procedural correctives need an explicit runtime mechanism or a verified baked representation.

| Render-loop setting in disposable process | Active working set / private bytes | Teardown |
| --- | --- | --- |
| Default | 179.3 MB / 182.3 MB | Timed out inside the existing `QQuickView.close()` call |
| `QSG_RENDER_LOOP=basic` | 156.9 MB / 168.6 MB | Closed, released the diagnostic input, and exited normally |

Both used the Direct3D 11 backend. The A/B narrows investigation to behavior affected by the render loop, without proving the underlying deadlock mechanism. The watchdog ended only its disposable default-mode subprocess. The basic-loop result is a candidate for separate repeated startup, shutdown and workload testing. No production configuration was changed. [Default trace](qt_default_console.txt) · [Default observation](qt_default.json) · [Basic observation](qt_basic.json) · [Qt Quick render-loop documentation](https://doc.qt.io/qt-6/qtquick-visualcanvas-scenegraph.html)

## Reproduction

From the project root. Benchmark and native commands update fixed filenames under this stage. Archive evidence before running again.

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues1/tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues/tests -v
& .\.venv\Scripts\python.exe -B -m BlackPrince.ues1.benchmark
& .\.venv\Scripts\python.exe -B BlackPrince/staging/UES-1/verification/qt_transport.py
& .\.venv\Scripts\python.exe -B -m pip check
$blender = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$python = 'C:/Program Files/Python312/python.exe'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues1/verify_blender.py
& $python -B -m BlackPrince.ues1.publication publish
& $python -B -m BlackPrince.ues1.publication open --blender $blender --smoke
git --no-optional-locks -c core.safecrlf=false diff --check
```

Set the math-thread environment requests in a dedicated shell for reproducing this diagnostic. The Movement Lab launcher limits them to its Blender child process.

## Rollback boundary

Remove only the UES-1 additions after reviewing current changes. The stage has exact before-state copies of the four governance files. Retain independent owner observations and raw verification reports. The approved UES-0 launcher, Master and active Lab require no restoration.
