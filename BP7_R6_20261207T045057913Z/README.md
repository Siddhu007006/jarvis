# BP7 R6 shoulder correction

`BlackPrince_BP7_r6.blend` is the final Blender model. R5 is the rollback file. The source and all earlier models were read-only inputs.

## Cause and correction

The visible V-shaped opening was at the front armhole where `body` meets `cloth1`. Rays through the dark pixels in R5 hit the inside wall of the torso. The visible skin edge had separated from matching garment vertices that occupied the same positions in the bind mesh. The R6 rays hit the front skin in the same pixels.

The primary left seam is `body` vertices 4213, 4356 and 4223 paired with `cloth1` vertices 41, 137 and 81. The right seam is `body` vertices 4436, 4566 and 4446 paired with `cloth1` vertices 245, 340 and 283. The end pairs 4355/136 on the left and 4565/339 on the right serve as fixed anchors. No garment vertices move.

R6 adds eight pose-dependent morphs with a combined support of ten skin vertices. The rim-only trial closed the opening. The final variant also moved two adjacent skin vertices on each side along the armhole to soften a diagonal shading change. There are no deltoid cap, elbow, or lower-body edits. Existing weights, shape keys, and animation curves are unchanged.

## Verification

- Reopened the final file in a fresh Blender 5.3 process. At all 337 integer frames every evaluated bone matrix matched R5, as did every evaluated vertex outside the ten-vertex patch. The entire model matched R5 during the clap and prayer span from frame 217 through 265 and at both neutral endpoints.
- Checked the bind geometry, topology, UVs, material slots, packed textures, original shape keys, skin weights and existing actions against R5. These matched.
- Inspected paired front, side and three-quarter renders for the overhead, left and right waves, and Absolute Cinema. The dark opening is gone in the checked views and the outer shoulder contour is retained. The supporting check found no patch faces that reversed or newly degenerated at the sampled frames.
- The sampled left seam separation dropped from 14.76 mm to 0.024 mm overhead at frame 37, from 14.65 mm to 0.015 mm during the wave at frame 73, and from 14.03 mm to 0.051 mm at Absolute Cinema frame 283. Visual acceptance used the Blender Workbench comparisons. The measured checks sample integer frames.

## Files and reproduction

- `comparisons/armhole_detail.png` highlights the specific wedge. The other comparison sheets contain all three views.
- `verification.json` contains the 337-frame record. `region_trace.json` and `region_trace_r6.json` record the original and final ray hits. `seam_evidence.json` shows the bind correspondences. The early trials are retained separately.
- R5 SHA-256 is `1ffe62baa9a467427ea2273c6fe6fbb654d79eb07173e80cb3be5aff43008b35`. R6 SHA-256 is `01a7c7344fbafe7bc71e6ef56fc813a6091685151a2b71ef67f6fc825484af2c`.

Use a fresh output directory. Set `$r5`, `$scripts`, `$out` and `$blender` to the absolute paths for the R5 model, these scripts, the new directory and the Blender executable.

```powershell
& $blender -b --disable-autoexec $r5 -t 3 --python-exit-code 7 --python "$scripts\correct_r6.py" -- $out rim_with_inner_support
$r6 = Join-Path $out 'BlackPrince_BP7_r6.blend'
& $blender -b --disable-autoexec -t 3 --python-exit-code 8 --python "$scripts\verify_r6.py" -- $r5 $r6 $out
& $blender -b --disable-autoexec $r5 -t 3 --python-exit-code 7 --python "$scripts\render_r6.py" -- $out r5 isolation
& $blender -b --disable-autoexec $r6 -t 3 --python-exit-code 7 --python "$scripts\render_r6.py" -- $out r6
```
