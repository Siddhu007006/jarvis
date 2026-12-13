# Staged UES-2.9–2.11 core body

One goal can combine a chest turn, a spinal bend, pelvic orientation, independent hip rotations and chest expansion with the existing cervical targets. The stage uses the UES motor's committed pose and the same Blender adapter as earlier regions. A bounded, weighted chest field drives the temporary breathing shape on skin and clothing. Reset restores the exact evaluated neutral meshes in the headless test.

| Scope | Implemented | Qualification still open |
| --- | --- | --- |
| UES-2.9 · Chest and breath | Shared chest articulation and continuous breathing level | Breathing depth and rib anatomy, cloth contact and natural breathing cycles |
| UES-2.10 · Spine and waist | Bounded three-axis spine and pelvis control with chest, neck and head participation | Separate vertebral segments, load transfer, clothing and combined deformation |
| UES-2.11 · Pelvis and hips | Independent axis charts, bilateral combinations and inherited downstream pose | Knee and ankle objectives, planted-foot and balance constraints, deformed skin and contact qualification |

The axis design draws on [thoracolumbar coupled motion measurements](https://onlinelibrary.wiley.com/doi/10.1002/jsp2.1257), [measurements of three-dimensional trunk–pelvis coordination](https://pubmed.ncbi.nlm.nih.gov/29395226/) and [CT-based rib motion measurements](https://journals.physiology.org/doi/10.1152/japplphysiol.01046.2020). The current character ranges are conservative diagnostic bounds. They are specific to its available rig and need visual evaluation.

## Evidence

- [Headless Blender verification](verification/native_core.json) for chest expansion, spine and chest with head, left hip, right hip and coupled core motion. The held breath moved the skin by up to 3.231 mm and the garment by 4.174 mm.
- [Native Movement Lab](verification/movement_lab.json) uses an independently reopened disposable copy. Its automated verdict files live under `verification/native_owner/`. Owner verdicts go under `owner/`.
- [Historical replay](verification/blender_regression.json) independently evaluates 337 exact R6 frames and replays 294 BP8 diagnostic clips over 11,593 frames. Historical BP8 technical failures retain their previous disposition.
- [Publication](publication.json) pins the source modules, foundation asset hashes, evidence and inherited hair publication. [Owner review](OWNER_REVIEW.md) is the manual verification entry point.

## Desktop transport boundary

| Capability | Native Windows result |
| --- | --- |
| Pack and load a disposable Master export | 28,588,148 → 22,396,540 bytes. All 457 reference ranges match byte-for-byte after repack. Qt bound 53 humanoid bones and 18 morph targets under existing admission. |
| Standard bone and mouth morph | Changing one forearm binding and one mouth morph changed sampled rendered pixels. Restoring both returned the exact sampled neutral image. |
| Neutral Blender-to-Qt parity | Visual comparison is partial. The frontal silhouette and main texture pattern are recognizable. Qt shows brighter skin, dark sleeve and stocking detail loss, and visible sampling artifacts. Different framing and preview lighting limit the comparison. [Source](verification/neutral_blender.png) · [Qt](verification/neutral_qt.png) · [Findings](verification/neutral_visual.json) |
| UES breathing, facial and oral correctives | The Blender stage computes local channels at evaluation. A standard skeleton and exported VRM expression mapping do not carry the Blender drivers, collision feedback or UES solver. A small verified adapter must explicitly publish supported channels. |
| Hair and scalp | The disposable Master export had no mapped VRM spring chains. Existing UES-2.8 hair dynamics and its contact proxies remain local to the staged adapter. |
| Resource lifecycle | Admitted Black Prince runs released their render views. Five same-process show/hide cycles with the lighter development VRM destroyed every view and cleaned its temporary resources. Post-hide private bytes stayed within 458.66–469.42 MiB. Thread count settled at 19 after each hide, from 35 while bound and six before the first opening. Sustained attribution and whole-Jarvis mixed-load tests remain open. [Lifecycle samples](verification/reopen_cycles.json) |

Replay the byte pack with `python -B -m tools.pack_avatar_vrm <source.vrm> <new-output.vrm>`. The [native renderer evidence](verification/desktop_transport.json) was captured with independent 10-second processes. Use `python -B -m benchmarks.avatar_runtime <packed.vrm> --static --motion-probe --seconds 10` to exercise the standard bindings. The production character settings and authored assets remain outside this diagnostic.
