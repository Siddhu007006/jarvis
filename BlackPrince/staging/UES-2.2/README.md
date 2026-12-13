# UES-2.2 elbow, forearm and upper-arm review

**Staged for owner verification.** Bilateral articulation and its coordination with UES-2.1 are working in the disposable Anatomy Lab. The localized skin correction improves some deep-bend and forearm measurements. Deep flexion can still compress the inner elbow, and near-wrist creasing remains apparent in high-roll poses. The preceding [UES-2.1 closure](UES-2.1-CLOSURE.md) preserves all deferred shoulder defects.

## Open the Anatomy Lab

From the Jarvis repository in PowerShell:

```powershell
& .\BlackPrince\staging\UES-2.2\Open-MovementLab.ps1
```

Open **Black Prince → UES-2.2 Arm Anatomy Lab → Open Arm Review**. Choose a guided case, then **Run Selected Review**. Use **Pause**, **Resume**, or **Stop After Segment**. Use **Movement speed** before starting and **Loop guided case** for repeated inspection. Turn looping off to end on a pose and save a verdict. **Reset** returns to bind.

Use **Actuate** to choose either side or both. **Elbow flexion** and **Pronation / supination** sliders set the target for **Apply Targets**. Positive roll is pronation, negative is supination, and 0° is the calibrated thumb-up direction. Enable **Include shoulder targets** to actuate the upper arm through the existing shoulder profile in the same command. The panel shows measured angles and the roll envelope at the selected flexion.

Switch between **Elbow** and **Forearm** close-ups, choose **Front**, **Side**, **Rear** or **¾**, and inspect **Skin** and **Dressed**. Use **Correction on · compare off** at the same bone pose. Record your verdict before changing the pose. **Exit to existing Movement Lab** restores access to earlier stages and legacy actions. [Owner checklist](OWNER_REVIEW.md)

## Anatomical basis and asset inspection

The humeroulnar hinge drives flexion and extension. Forearm roll is produced by the radius moving around the ulna through the proximal and distal radioulnar joints. In-vivo measurements show that the axis and articular relationship vary and that elbow position affects the distal joint kinematics. The rig implements a hinge and a distributed axial approximation using the available landmarks. It does not simulate individual radius/ulna bodies, ligaments or translations. [ISB upper-limb coordinates](https://isbweb.org/images/documents/standards/Wu%20et%20al%20J%20Biomech%2038%20%282005%29%20981%E2%80%93992.pdf) · [In-vivo helical-axis study](https://pubmed.ncbi.nlm.nih.gov/20483515/) · [Influence of elbow flexion](https://pubmed.ncbi.nlm.nih.gov/19576700/)

The published human functional arc provides context for an engineering chart of **0–138° flexion**. Pose-dependent limits reduce supination near extension and in deep flexion and reduce pronation at high flexion. The source bind is about 88.68° pronated relative to the radial-line thumb-up calibration. At 138° the allowed range is −60.4° to 72°. The bounds keep every generated interpolation inside the chart. The ranges do not specify safe human motion or calibrated anatomical landmarks such as an epicondylar scan. [Functional elbow range](https://pure.johnshopkins.edu/en/publications/a-biomechanical-study-of-normal-functional-elbow-motion/) · [Original rig audit](verification/rig.json)

The pin-matched skin has an approximately 235 mm forearm and a weighted shaft helper at 47% of its length on each side. The elbow rotates about the upper-arm-local hinge, with separate signed roll at the weighted helper and distal hand binding. Wrist location is invariant under roll at fixed flexion. No extra deform bone or independent wrist actuator was added. The audit found more split and duplicate vertex candidates near the right elbow than the left. The shoulder calibration and R6 actions remain unchanged. [Canonical audit](verification/rig.json)

The local correction uses a common-pivot elbow arc to reduce linear-blend collapse, a continuous axial gradient to reduce shaft and wrist-transition pinching, and bounded anterior contraction and posterior lengthening based on flexion. It writes only a temporary renderer shape. An outward-displacement guard limits elbow-tip inflation. The second surface trial extended the axial blend through the wrist junction and tightened the outer elbow profile. The initial trial remains available separately. [Initial comparison](verification/initial-surface-trial/elbow_138-comparison.jpg) · [Current comparison](verification/elbow_138-comparison.jpg)

## Verification results

| Check | Result |
|---|---|
| Articulation | 1,242 evaluated Blender samples across 28 paths, including seven seeded held-out bilateral shoulder-plus-elbow targets and three repeated flexion cycles. Maximum measured angle error was below 0.00003°. |
| Deformation | At left 138° the worst sampled nondegenerate triangle improved from 13.5% to 23.6% of bind area. Two left and one right elbow triangles still fell below 32% of bind area at that pose. Some combined poses still show strong compression. At the separate 108° left / 95° right combined target, the worst right triangle fell from 6.4% to 5.9%, even as the low-area count improved from nine to eight. The visual gate remains open. |
| Twist | In the left supination pose, four sampled shaft bands showed approximately 4°, 24°, 44° and 112° of skin roll away from bind. The hand reached the requested angle. A crease persists near the hand seam. |
| Isolation | Zero sampled skin and garment difference after a bind reset. The corrective changed only vertices in the 823-index arm support. The garment mesh was identical with the arm corrective off and on at each sampled endpoint. This check provides no collision or contact qualification. |
| Performance | Headless motor, pose mirroring and skin step took 15.27 ms median, 18.62 ms P95 and 40.63 ms max. Viewport FPS and memory attribution were outside the measurement. |
| Regression | Independent reopen matched 337 R6 frames on the Master and the disposable Lab. All 294 BP8 clips and their 11,593 frames replayed. Historical technical failures remain in their original reports. |
| Automated owner workflow | 39/39 checks in a visible Blender window across all six guides. The smoke measured evaluated skin displacement, checked pause/resume and same-pose comparison, and restored the prior Lab. Owner perception, anatomical fidelity and manual slider operation remain separate. |
| Repository and assets | 58/58 portable arm and inherited tests passed. The source syntax, dependency and Git whitespace checks passed. All 348 protected hashes match the recorded baseline. |

[Per-case numerical evidence](verification/arm.json) · [Native UI evidence](verification/native.json) · [R6 and BP8 replay](verification/blender_regression.json) · [Left forearm](verification/left_supination-comparison.jpg) · [Right forearm](verification/right_supination-comparison.jpg) · [Shoulder and elbow combined](verification/combined-comparison.jpg)

### Reproduction

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
& $blender -b --factory-startup --disable-autoexec --threads 3 BlackPrince/BlackPrince_Master.blend --python-exit-code 19 --python BlackPrince/arm22/rig_audit.py
& $blender -b --factory-startup --disable-autoexec --threads 3 --python-exit-code 19 --python BlackPrince/arm22/replay.py
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 19 --python BlackPrince/arm22/verify.py
$cases = @('BlackPrince/arm22/tests','BlackPrince/shoulder21/tests','BlackPrince/ues2/tests','BlackPrince/ues1/tests','BlackPrince/ues/tests')
foreach ($suite in $cases) { & .\.venv\Scripts\python.exe -B -m unittest discover -s $suite }
& .\.venv\Scripts\python.exe -B -m pip check
& .\.venv\Scripts\python.exe -B -m BlackPrince.arm22.publication publish
& 'C:\Program Files\Python312\python.exe' -B -m BlackPrince.arm22.publication open --smoke
git -c core.safecrlf=false diff --check
git -c core.safecrlf=false diff --cached --check
```

The Master and active owner-saved Lab remain preserved. For rollback, close the disposable session and use the UES-2.1 launcher. Before-state model and governance copies and their hashes are in [baseline](baseline/). No promotion or UES-2.3 is authorized by this handoff.
