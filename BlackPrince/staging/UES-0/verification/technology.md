# UES-0 technology compatibility and measurements

## Installed platform and dependencies

Windows 11 build 26300, AMD64, CPython 3.12.10. Blender 5.3.0 ran both headless and with a real desktop window. The project virtual environment already had PyQt6 6.12.1, Qt 6.12.0 and NumPy 2.5.5. The canonical proof uses Python's standard library. Blender evaluation uses Blender's packaged Python and its native APIs.

MuJoCo 3.8.1, Mink 1.1.1, qpsolvers 4.13.0 and DAQP 0.8.2 ran from binary wheels in a separate disposable Windows Python 3.12 environment. Initial sandbox DNS failed. Dependency resolution then rejected MuJoCo 3.6.0 for Mink 1.1.1 and DAQP 0.7.2 for the resolved qpsolvers requirement. The final pins passed `pip check`. Dependencies include NumPy, SciPy and the Python bindings' GLFW/PyOpenGL dependencies. The headless run created no OpenGL context. Jarvis requirements and virtual environment were preserved. The exact audited dependency set is in [requirements-engine-audit.txt](../../../ues/requirements-engine-audit.txt).

| Candidate | Role, compatibility and licensing |
| --- | --- |
| Blender FK and IK | Native skeleton, authoring and evaluated deformation reference. Native two-bone IK worked on Black Prince without saving a modification. Blender's distribution is GPL. [IK Constraint](https://docs.blender.org/manual/en/4.5/animation/constraints/tracking/ik_solver.html) · [Blender license](https://www.blender.org/about/license/) |
| Rigify | Installed add-on detected in Blender. Consider a non-deforming authoring layer with verified mapping. Rig generation was outside this trial. Rigify is licensed under GPL. [Rigify documentation](https://docs.blender.org/manual/en/4.5/addons/rigging/rigify/rig_features.html) · [Rigify primary source](https://github.com/blender/blender-addons/tree/main/rigify) |
| NumPy | BSD-3-Clause. Float64 FK baseline with existing Python installation. Useful as reference calculations and a candidate batch optimization only if profiling warrants it. [NumPy license](https://numpy.org/doc/stable/license.html) |
| MuJoCo | Apache-2.0. Supported native Windows/Python wheel installed. Synthetic kinematic inventory compiled from real Black Prince topology. Physics, contacts and dynamics were outside this test. [Official Python bindings](https://mujoco.readthedocs.io/en/stable/python.html) · [Pinned wheel](https://pypi.org/project/mujoco/3.8.1/) · [License](https://github.com/google-deepmind/mujoco) |
| Mink | Apache-2.0. Differential IK with MuJoCo and separately pinned QP solver. Three simultaneous site tasks ran on the synthetic rig. Anatomical limits, contacts and natural movement remain open. [Mink source](https://github.com/kevinzakka/mink) · [Pinned release](https://pypi.org/project/mink/1.1.1/) · [DAQP source](https://github.com/darnstrom/daqp) |
| Qt Quick 3D | Existing renderer uses Qt RuntimeLoader and a bounded VRM parser. Keep it as a candidate renderer behind a pose adapter. Review per-module and PyQt distribution terms before shipping. [RuntimeLoader](https://doc.qt.io/qt-6/qml-qtquick3d-assetutils-runtimeloader.html) · [Qt licensing](https://www.qt.io/licensing/) · [PyQt licensing](https://riverbankcomputing.com/software/pyqt/) |
| glTF and VRM | Existing interchange contracts carry skinning, animation, morph targets and VRM humanoid, expression and spring metadata. Blender constraints, drivers and pose-dependent logic need baking or explicit runtime implementation. Asset rights and renderer acceptance are separate gates. [glTF 2.0 specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html) · [VRM features](https://vrm.dev/en/vrm/vrm_features/) |

## Headless witness

The table uses the external-engine run with process-local environment requests `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1` and `MKL_NUM_THREADS=1`. Timings are per call on one machine with the desktop otherwise in use. Units are milliseconds. Each row measures distinct work.

| Operation | Samples | P50 | P95 | Scope |
| --- | ---: | ---: | ---: | --- |
| Standard-library FK | 300 | 2.032 | 2.562 | All 166 source transforms |
| NumPy FK | 300 | 0.482 | 0.751 | Same transforms, maximum position disagreement 6.72e-16 m |
| MuJoCo kinematic pass | 300 | 0.011 | 0.018 | 166 bodies, 14 fixture-only hinges, maximum position disagreement 3.15e-15 m |
| Mink IK step | 180 | 0.580 | 0.972 | Head, hand and foot tasks; the numerically solved fixture has no anatomically calibrated limits |
| Blender native pose update | 40 | 2.569 | 3.690 | Writes pose channels and evaluates the scene. See the final replay report. |
| Blender native IK update | 60 | 1.074 | 1.528 | Two bones, bounded target sweep, maximum endpoint error 38.1 µm |

MuJoCo fixture compilation took 12.85 ms. The largest final Mink task residual norm was approximately 1.03e-14 in the fixture objective. The synthetic inertial parameters exist only to compile the model. They do not characterize the character. Blender's test exercises evaluation on the actual mesh and rig. The native Blender IK check establishes an engine capability only.

### Memory

These are cumulative process snapshots in decimal MB. The differences include library imports, thread pools, retained allocations and solver setup. They are not attribution by library.

| Process checkpoint | Default working set / private | Single-thread-request working set / private |
| --- | ---: | ---: |
| Start | 28.9 / 16.4 | 28.7 / 16.4 |
| After standard-library FK | 29.6 / 17.4 | 29.5 / 17.4 |
| After NumPy | 38.4 / 394.6 | 37.6 / 23.9 |
| After MuJoCo FK | 56.2 / 420.3 | 55.2 / 49.4 |
| After Mink solves | 75.5 / 854.5 | 73.9 / 112.9 |

Neither run establishes a desktop or steady-state production budget. The low-commit trial shows why a future deployment evaluation must record environment and native thread behavior. Repeated paired measurements, traced allocations, dynamics, contacts, renderer and GPU/VRAM telemetry remain future measurements. No backend was chosen.

## Qt and historical VRM transport

A controlled native Qt event loop rendered the existing development VRM on Direct3D 11. It exposed 12 morph bindings and produced a frame with 34,431 nontransparent pixels. Load and rig binding took about 1.25 seconds. Working set and private bytes were 51.2 MB and 23.7 MB before creating the view and 183.4 MB and 551.7 MB with the view active. Threads went from 7 to 38. This diagnostic used normal-quality settings and the existing development avatar, with no Jarvis startup or GPU/VRAM measurement.

Shutdown was partial. Calling the existing avatar controller's close path blocked inside `QQuickView.close()` with and without the event loop still running. The bounded diagnostic ended its own subprocess and moved temporary input under a disposable directory for cleanup. This reproduces a renderer integration risk in this environment. The UES-0 Blender review path passed independently. No production Qt code changed.

The existing parser accepted the historical BP7 R3 and R4 files at about 16.8 MB, with 53 humanoid bindings and 13 expression entries each. R2 was rejected at 26.65 MB by the existing 24 MiB parser limit. Parser acceptance is separate from rendering and deformation fidelity. No new canonical Black Prince export or integration was attempted.

```powershell
& .\.venv\Scripts\python.exe -B BlackPrince/staging/UES-0/verification/qt_transport.py
```

[Native render checkpoint](qt_transport.json) · [Shutdown timeout trace](qt_transport_console.txt)

## Reproduction

From the Jarvis repository root, use an isolated disposable CPython 3.12 environment:

```powershell
$auditVenv = Join-Path ([System.IO.Path]::GetTempPath()) ('blackprince-ues0-' + [guid]::NewGuid().ToString('N'))
& 'C:\Program Files\Python312\python.exe' -m venv $auditVenv
$auditPython = Join-Path $auditVenv 'Scripts\python.exe'
& $auditPython -m pip install --only-binary=:all: -r BlackPrince/ues/requirements-engine-audit.txt
& $auditPython -m pip check
& $auditPython -B -m BlackPrince.ues.benchmark --external
& $auditPython -B -m BlackPrince.ues.benchmark --external --blas-one
```

Benchmark commands write new observations at fixed filenames. Archive the supplied originals before rerunning. [Default environment](engine_external.json) · [Single-thread request](engine_external_blas1.json) · [Existing environment reference](engine_reference.json) · [Native Blender verification](blender_verification.json).

