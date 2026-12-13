# UES-2.7 Oral Anatomy

## Source findings

The independently reopened Master contains separately connected upper and lower lip surfaces, the cheeks and chin in the main facial surface, separate upper and lower teeth, a mouth lining and two tongue components. The tongue surface and support contain 136 vertices combined. The tongue bone has no skin influence, and there is no physical jaw bone. Jaw opening and visible tongue motion are already authored as shape keys. The pinned VRM1 vowel mappings and all source morphs remain intact. The mouth lining has 32 boundary edges and does not provide a closed, separately qualified palate.

The model uses a virtual mandible constrained to a stylized rig-specific envelope. Angular opening combines with progressively increasing glide. Lower teeth follow the virtual transform as a rigid group and upper teeth stay skull-fixed. The authored opening supplies localized residual shape changes at the cheeks, chin, cavity and lips. The 12 lip seam witnesses derive from matched upper/lower bind vertices that separate under the authored opening. Lip closure blends the nearby surface toward the source lip line, then brings the paired seam witnesses together. The visible tongue components move with the virtual mandible and have independent tip, body, curvature and lateral targets. Extension is limited by available jaw opening and closure. An aperture-based tip correction guides protrusion through the opening.

Published anatomy describes rotation and translation during mandibular opening, with differing contributions over the excursion. The stage represents those mechanisms with a continuous bounded coupling and uses independent articulator controls consistent with speech production studies. Its axis, excursion and soft-tissue parameters are character-specific approximations. [Mandibular rotation and translation](https://pubmed.ncbi.nlm.nih.gov/19173245/) · [Real-time MRI of the TMJ](https://pubmed.ncbi.nlm.nih.gov/32789311/) · [Parametric vocal-tract articulation](https://pmc.ncbi.nlm.nih.gov/articles/PMC8715799/)

## Control and verification boundaries

- `mk37.ues2.oral_goal/1` carries 17 normalized scalar objectives. Six virtual control groups use the existing UES target, motor, commit and feedback path. The native adapter composes oral, ocular and facial motion in one disposable key. Head and neck use the existing skeletal adapter.
- Lower-jaw movement, lip seam witnesses, tongue-front travel, independent and combined control ranges, continuous generated transitions, repeated reset and inherited composition are verified against evaluated Blender geometry. Contact reports count candidate intersecting triangle pairs by structure. A matching seam witness and a BVH count do not certify a sealed oral cavity, contact force or safe clearance.
- The two teeth groups and tongue are actual visible mesh. Tongue-to-lower-teeth overlap candidates occur in the undeformed source and persist in the diagnostic range. Lip, tooth and lining overlap candidates can vary with the pose. Palate clearance and full jaw-to-neck and cheek deformation remain unqualified. Observable appearance and deformation remain subject to owner review.
- This stage provides continuous oral parameters for future speech synchronization. The speech guide is a small set of diagnostic objectives. The project’s existing voice pipeline and saved VRM expressions remain unchanged.

## Evidence

- The Blender 5.3 run exercised 29 isolated sweep tracks at four levels and 2,614 motor-and-mesh update ticks. Median update time was 8.70 ms, P95 was 11.21 ms and the maximum was 39.72 ms, including the motor tick and native view-layer update. These local timings do not include a rendered frame budget or runtime deployment.
- The fully open guide measured 22.35 mm at the central lip witnesses, with mean lower-teeth displacement of −10.05 mm vertically and unchanged upper teeth. The closure guide reached zero separation at all 12 mapped witnesses. The tongue tip extended 17.49 mm farther forward between the two tongue guide targets. In that extension, the BVH returned 82 tongue/lower-tooth and four tongue/lining candidates, compared with 36 and zero in neutral. The closing render retains a faint lower contour and the deep-open render retains below-lip creasing.
- The independent native viewport run passed 65 checks across nine guides, an isolated channel target and a combined target. It saved distinct automated traces and removed its disposable session. The 107 Black Prince portable tests passed, including five focused oral tests. Syntax compilation covered 269 current Black Prince Python files. Dependency and Git whitespace checks passed. The historical replay matched all 337 R6 frames and replayed 294 BP8 clips across 11,593 frames. Replaying BP8 preserves its historical failures.
- The delivery check matched 1,301 protected paths and five exact before-state copies against their hashes. Git branch, HEAD and all 117 porcelain records matched the starting snapshot.
- [Source structure and topology](verification/source.json) and [mapped oral landmarks](verification/landmarks.json)
- [Evaluated motion, geometry and timing](verification/oral_verification.json), [Blender viewport smoke](verification/native.json) and [historical playback](verification/blender_regression.json)
- [Render evidence](verification/renders) and [owner review checklist](OWNER_REVIEW.md)
- [Exact before-state hashes](baseline/before_state.json) and [protected source manifest](baseline/hashes.json)
- [Delivery manifest](verification/delivery.json), [headless Blender log](verification/blender-run.txt) and [native Blender log](verification/native-run.txt)

## Reproduce the checks

```powershell
$b = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$p = 'C:/Program Files/Python312/python.exe'
$env:OPENBLAS_NUM_THREADS = '1'
& ./.venv/Scripts/python.exe -B -m unittest discover -s BlackPrince/oral27/tests -v
& ./.venv/Scripts/python.exe -B -m pip check
git diff --check
& $b -b BlackPrince/BlackPrince_Master.blend --disable-autoexec -t 3 --python-exit-code 19 --python BlackPrince/oral27/replay.py
& $b -b BlackPrince/BlackPrince_Master.blend --disable-autoexec -t 3 --python-exit-code 19 --python BlackPrince/oral27/verify.py
& $p -B -m BlackPrince.oral27.publication publish
& $p -B -m BlackPrince.oral27.publication open --smoke
```

The authored Master and owner-saved active Lab are kept in place. The published stage opens a verified disposable copy, registers its review controls and stores owner verdicts separately. To return to the preceding staged review, use the R2 launch instructions. To reverse governance changes, use the three matching before-state copies in this stage after checking for newer edits. An immutable master rollback is unnecessary for this stage because its source hash is identical.
