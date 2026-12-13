# Black Prince BP7 R5

R5 changes the clap height and restores the original elbow silhouette. It was built in Blender 5.3 from the hash-verified R4 file. The original FourIssue preview was opened separately as a visual and elbow-weight reference. Neither input was written.

## Results

| Check | Result |
| --- | --- |
| Clap height | The palm-pad center moved from 1.4503 m to 1.3050 m at both closures, frames 229 and 253. The center is about 140 mm in front of the bodice at that height. Frames 217 and 241 are the two open beats. |
| Palm alignment and clearance | R5 retains 31.3% opposed pad area within 3 mm and a 1.09 mm minimum sampled gap. The rigid-only first attempt intersected the bodice at closure. A 35 mm forward adjustment at contact cleared the measured intersections with a fixed elbow solution. Across frames 200–264 the audit found zero cross-arm, arm-to-torso, and body-to-clothing triangle pairs in its partitions. |
| Motion and prayer | Humerus drift stayed below 0.001° through frames 217–253. The maximum wrist step across entry, clapping and return to prayer decreased from 12.84° in R4 to 10.28° in R5. Frame 265 retains the R4 prayer pose exactly. |
| Elbow silhouette | Restored 392 local vertex-group rows from FourIssue and removed elbow-only displacement from 35 R4 corrective keys. All 396 sampled vertices in the elbow regions matched the original exactly at the checked wave and Absolute Cinema poses. The comparison retains the original crease and arm thickness. |
| Preservation | All evaluated pose channels outside frames 200–264 matched R4 at all 337 integer frames. Unrelated bone channels matched at every frame. The rig, mapping, topology, original shape keys, material assignments, UVs and packed image hashes matched. Outside the elbow region the compared body vertices matched R4 in the protected reference poses. Neutral maximum displacement was 0.03 µm. |

Same-arm triangle pairs remain under the earlier BVH probe, with zero sampled signed depth. The palm gap and collision results are evaluated samples, with no claim about pressure or collisions between sampled frames. The camera comparisons use Blender's Workbench geometry preview.

## Evidence

- `BlackPrince_BP7_r5.blend` is the final model. SHA-256 is `1ffe62baa9a467427ea2273c6fe6fbb654d79eb07173e80cb3be5aff43008b35`.
- `clap_comparison.png`, `elbow_comparison.png`, and `clap_transitions.png` compare the geometry and motion. The final and original were independently reopened and rendered. Each has 60 images under `renders`.
- `verification_summary.json` includes input and output hashes, pose checks, collision partitions, palm coverage and sampled silhouette deltas. The full reports are `original_audit.json`, `r4_audit.json` and `r5_audit.json`.
- `initial_shared_pitch` retains the rigid-only Blender trial and clipping measurements. `local_clearance` records the successful refinement. The final file is byte-identical to the refined candidate and was reopened from its final location.

## Reproduction

Use a fresh output directory. Set `$r4` and `$original` to the two absolute blend paths, `$r4Evidence` to the R4 evidence directory, `$scripts` to the directory containing these scripts, and `$blender` to the installed Blender executable. The metadata and frozen partitions used by verification come from the R4 evidence directory.

```powershell
& $blender -b --disable-autoexec -t 3 --python-exit-code 7 --python "$scripts\correct_r5.py" -- $r4 $original $out 0.035
$r5 = Join-Path $out 'BlackPrince_BP7_r5.blend'
& $blender -b --disable-autoexec $original -t 3 --python-exit-code 8 --python "$scripts\verify_r5.py" -- $out original $r4Evidence
& $blender -b --disable-autoexec $r4 -t 3 --python-exit-code 8 --python "$scripts\verify_r5.py" -- $out r4 $r4Evidence no-render
& $blender -b --disable-autoexec $r5 -t 3 --python-exit-code 8 --python "$scripts\verify_r5.py" -- $out r5 $r4Evidence
```

Run `summarize_r5.py` from the evidence directory using Python with NumPy and Pillow, passing the absolute R4 evidence directory. The summary script reads the audits beside itself. Use the parent R4 model by itself to roll back R5.
