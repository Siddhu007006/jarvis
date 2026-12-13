# Black Prince live desktop preview

The opt-in desktop app now draws Black Prince from the existing UES publisher. The preview sends bounded shoulder, cervical, ocular, facial and core objectives to one CoreMotor. The Qt adapter projects each committed rotation into its matched exported bone basis. It uses the existing hair simulation for the 23 matching helper bones. The packaged VRM carries the UES breathing field on the skin and the garment as two named morph bindings.

```powershell
& .\.venv\Scripts\python.exe -B .\main.py --desktop-mvp --avatar
```

Allow a few seconds for the arms to lower. Watch the chest and eyelids during idle, then move the pointer near the character to check gaze. Ask **Battery status** to exercise a local reply while the character is moving. If you already have speech configured, ask a short question to see the mouth follow the current playback envelope. Concentrate on the arm and sleeve contour, eye tracking, blink closure and any hair jump when a new turn starts.

The speech motion is a single audio-driven opening shape. The staged oral coarticulation, orbital and hand correctives, contact qualification, and unrestricted body movement remain separate work. Qt readbacks and synthetic playback level events verified this preview. Owner visual observations and physical audio tests remain separate.

## Native verification

Both runs exercised the actual Windows Jarvis entry point through the same synthetic listening, processing and speaking sequence under MODERATE pressure. The native Qt readbacks changed for both breathing targets, blink and mouth independently. The compact run lowered the arm by about 59°, reached about 9° of head rotation, and produced about 12° of hair-helper rotation. The app also completed and verified a real read-only battery query, then released the companion view and stopped the managed runtime. [Compact run](verification/product-v2/runtime.json) · [Untrimmed run](verification/product-v1/runtime.json)

| Metric | Untrimmed live | Compact live |
| --- | ---: | ---: |
| VRM size | 22,985,004 bytes | 8,920,380 bytes |
| First observed frame | 3.25 s | 3.05 s |
| Working set before / active / after release | 58.50 / 446.16 / 324.54 MiB | 58.68 / 416.50 / 291.26 MiB |
| Private bytes before / active / after release | 29.42 / 840.23 / 658.21 MiB | 30.12 / 767.34 / 632.06 MiB |
| Median / P95 frame interval | 76.71 / 85.10 ms | 77.07 / 85.33 ms |
| Warm process CPU, one logical core basis | 30.5% | 35.3% |

These are short, single-run samples. The active and released allocations are process-wide. This comparison shows savings in file size and process memory, while frame cadence was similar. Windows GPU Engine and GPU Process Memory counters could not be queried in the available environment. The NVIDIA adapter returned zero load in all snapshots, which does not establish Direct3D utilization or VRAM attribution. A longer mixed-workload and repeat-reopen run remains open.

## Appearance and transport

The compact artifact preserves every bound VRM expression, embedded image, material, skin bind and base mesh buffer. The original Master and untrimmed export retain the other authored shapes. Qt had loaded a material and a render model both named `cloth1`. Selecting only models with morph target lists recovered the garment channel. The binding-order experiments remain recorded. [Native binding diagnosis](verification/live-v1-node-bindings/runtime.json)

The pressure-scaled render target now uses physical pixels. At 125% display scaling the 75% tier rendered at 263 × 384 for a 350 × 513 window. Remaining shading differences are visible on skin and dark clothing. The exported materials carry MToon and glTF unlit fallback data. Qt selected unlit materials in both native runs. This explains why adjusting the desktop lights cannot supply the missing toon shading response. [Qt PrincipledMaterial](https://doc.qt.io/qt-6/qml-qtquick3d-principledmaterial.html) · [VRM MToon specification](https://github.com/vrm-c/vrm-specification/blob/master/specification/VRMC_materials_mtoon-1.0/README.md)

The static preview remains available with `--avatar-static`. Both modes share existing resource-admission and chat fallback. The protected Blender Master and Movement Lab require no rollback.
