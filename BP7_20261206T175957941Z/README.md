# Black Prince BP7 reconstruction evidence

The original FourIssue preview and the BP6 audit are the input and reference. All generated files are in this timestamped workspace directory. The candidate and interchange exports are diagnostic builds. The original, V2 and BP6 audit are read-only inputs.

## R4 gate results

| Issue | Result | Evidence |
| --- | --- | --- |
| Shoulder and armpit | FAIL | Overhead shoulder-region log strain fell from 33.83 to 25.66. The three-quarter view still shows a sharp cut-like feature at the shoulder. |
| Collision-free clapping | FAIL | In frames 217–265 there were zero cross-arm pairs and zero body-to-clothing pairs in the audited partitions. At frame 229, 31.3% of each sampled palmar area was within 3 mm with opposing normals and the closest sampled gap was 1.10 mm. Same-arm intersections remained, with zero signed depth in the probes and up to 70 additional body-self overlap pairs in one clap frame. |
| Stable, natural waving and clapping | FAIL | Stability and direction passed separately. Humerus drift was below 0.001° in the repeated sections. R4 reduced R3's peak clap-transition wrist step from 18.23° to 12.84°. Elbow compression still crossed the severe-edge threshold in 12 left-wave and 23 right-wave frames. |
| Absolute Cinema preservation and deformation | FAIL | Shoulder, upper-arm, forearm and hand positions matched the source at frames 283 and 301. At frame 283, elbow stretch fell from 8.03× to 1.38× with zero severe elbow edges. The inner crease and body-self overlaps remain visible or detectable. |

The full timeline had 58 frames with severe elbow edges, down from 222. Maximum elbow stretch across the full timeline fell from 9.38× to 3.13×. Neutral vertex displacement was at most 0.00000012 m. A second Blender check measured zero evaluated displacement for 3,297 protected head vertices and 2,035 lower-body vertices across all 337 frames. The source, V2, BP6 JSON and original archive member were verified by SHA-256.

VRM export and re-import passed for the static rig. The re-import retained the 53 mapped humanoid bones and expression binding counts. The standard VRM export's skeletal channels remained static even though a morph animation track was present. The separate baked playback GLB passed generic Blender re-import. Skeletal motion and corrective morphs played together over 337 evaluated frames, with corrective weights active in 335. Both the R3 default Windows Qt renderer probe and the R4 probe with OpenGL requested exited with `0xC0000409`; native Qt playback remains unqualified.

- Main model is `BlackPrince_BP7_r4_Diagnostic.blend`.
- Numerical summaries are `summary_r4.json`, `audit_r4.json`, `audit_source.json`, and `protected_geometry.json`.
- Visual comparisons are `r4_comparison.png` and the original-sized renders in `renders/source` and `renders/r4`.
- Evidence from earlier unsuccessful passes is retained alongside R4. Blender's attempt to write a user thumbnail outside the workspace was denied. It still saved the blend and subsequent independent processes opened it.

## Implementation and reproduction

- `reconstruct.py` starts from the original preview, verifies its SHA-256, and builds one diagnostic revision. R4 retains the local shoulder and elbow weight reconstruction, animated corrective morphs and fixed-humerus clap from R3. R4 uses single eased quaternion paths into and out of the clap. The candidate retains the existing helper bones with their original channels. Preserve Volume stays off.
- `validate.py` independently reopens each blend. It compares the rest geometry, topology, existing morphs, UVs, material assignments, image data, rig and VRM mapping. It writes evaluated geometry and distinct body-self, body-clothing and body-hair measurements across frames 1–337. It renders front, side and three-quarter views of the critical poses.
- `validate_vrm.py` uses the installed VRM extension to export and re-import the model in separate Blender processes. The binary report records whether skeletal and morph channels carry animated samples. The re-import report records whether those channels produced visible pose state changes.
- `playback.py` uses the generic glTF exporter to bake the timeline. It joins disjoint skeletal and morph channels into one clip without rewriting the binary key samples. A fresh importer exercises the clip over all frames. This GLB is a playback artifact with glTF materials.
- `runtime_qt.py` is a separate Windows Qt Quick 3D load and render probe. The R3 attempt terminated with Windows status `0xC0000409` before it could write a frame or final JSON. The same R3 VRM passed the Jarvis asset reader. The exact cause of the native renderer failure remains unverified.
- `source_integrity.py` compares before and after hashes, including the archive member hash. `summarize.py` creates the compact numerical comparison and render contact sheet.
- `validate_protected.py` compares evaluated source and candidate head and lower-body vertices across the entire timeline.

Run these with Blender 5.3 and the installed VRM extension. Set `$blender`, `$source` and `$out` to absolute paths. Use a new empty output directory and place the scripts there. The summary utility requires Python with NumPy and Pillow.

```powershell
& $blender -b --disable-autoexec $source -t 3 --python-exit-code 7 --python "$out\reconstruct.py" -- $out r1
& $blender -b --disable-autoexec $source -t 3 --python-exit-code 8 --python "$out\validate.py" -- $out source
& $blender -b --disable-autoexec $source -t 3 --python-exit-code 7 --python "$out\reconstruct.py" -- $out r4
$candidate = Join-Path $out 'BlackPrince_BP7_r4_Diagnostic.blend'
& $blender -b --disable-autoexec $candidate -t 3 --python-exit-code 8 --python "$out\validate.py" -- $out r4
& $blender -b --disable-autoexec $candidate -t 3 --python-exit-code 9 --python "$out\validate_vrm.py" -- $out r4 export
& $blender -b --disable-autoexec -t 3 --python-exit-code 9 --python "$out\validate_vrm.py" -- $out r4 import
& $blender -b --disable-autoexec $candidate -t 3 --python-exit-code 9 --python "$out\playback.py" -- $out export r4
& $blender -b --disable-autoexec -t 3 --python-exit-code 9 --python "$out\playback.py" -- $out import r4
python -B "$out\summarize.py" r4
```

## Measurement limits

BP6 and BP7 use different triangle partitions and filtering. Compare source and candidate counts within the BP7 audit. The signed depth is a nearest-normal sample on intersecting triangles and does not certify global separation. Zero sampled depth can coexist with intersections. Palm coverage measures opposed pad area within 3 mm and does not measure pressure or declare continuous contact. Frame validation uses all integer frames and may miss collisions between two samples. Workbench renders show anatomy and silhouettes. The manifest checks preservation of Blender material assignments and packed image data, and the runtime tests assess separate format behavior.
