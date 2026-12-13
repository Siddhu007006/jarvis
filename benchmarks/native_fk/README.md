# Isolated native UES FK prototype

This compares the canonical 166-segment rigid forward-kinematics computation
with the existing Python implementation. It does not load a Blender asset,
provide the full motor system, or change Jarvis's production pose pipeline.

From the repository root in PowerShell, with MSVC, the Windows SDK and CMake
installed, build and run the x64 prototype:

```powershell
New-Item -ItemType Directory -Force benchmarks/native_fk/build | Out-Null
Push-Location benchmarks/native_fk/build
try {
  cmd /d /c 'call "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 >nul && cl /nologo /O2 /fp:precise /LD ..\fk.cpp /Fe:fk.dll'
  if ($LASTEXITCODE -ne 0) { throw 'Native build failed' }
} finally { Pop-Location }
.\.venv\Scripts\python.exe -B -m benchmarks.native_fk.compare benchmarks/native_fk/build/fk.dll --repeats 200
.\.venv\Scripts\python.exe -B -m unittest tests.test_native_fk_prototype
```

The parity check covers twelve generated poses and a component tolerance of
1e-12. Timings include both a prepared-input kernel and a more representative
variant that constructs Python inputs and output transforms. Neither result
measures full motor latency, rendering, GPU resources or memory improvement.
The native function's inputs must be validated and it returns an error for
malformed topology and quaternions. Full safety and visual equivalence remain
required before any production integration.

## Persistent state experiment

Build a separate DLL without replacing the first experiment:

```powershell
New-Item -ItemType Directory -Force benchmarks/native_fk/build-persistent | Out-Null
Push-Location benchmarks/native_fk/build-persistent
try {
  cmd /d /c 'call "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 >nul && cl /nologo /EHsc /O2 /fp:precise /LD ..\fk.cpp ..\persistent.cpp /Fe:persistent.dll'
  if ($LASTEXITCODE -ne 0) { throw 'Native build failed' }
} finally { Pop-Location }
.\.venv\Scripts\python.exe -B -m unittest tests.test_persistent_fk_prototype
.\.venv\Scripts\python.exe -B -m benchmarks.native_fk.persistent_compare benchmarks/native_fk/build-persistent/persistent.dll --frames 48
```

The prototype owns an immutable skeleton and reusable input and double-buffered
output arrays. It accepts batched sparse joint deltas and retains the last good
pose on validation failure. Instances are not thread-safe. The benchmark also
executes the actual Python desktop motor, and compares its poses to the native
canonical FK as a *shadow*, not as a replacement. UES anatomical charts and
constraints are not implemented by the native experiment; pose mismatch is
expected and must not be presented as motor or renderer parity.

To investigate that mismatch, `python -B -m benchmarks.native_fk.physical_shadow
benchmarks/native_fk/build-persistent/persistent.dll` reconstructs local
physical transforms from the existing motor's solved poses, then composes them
with native FK. It separately reports the invalid shortcut of interpreting
chart coordinates as physical rotations. This is a CPU-side shadow only; it
does not send data to the renderer or accelerate the authoritative pipeline.
