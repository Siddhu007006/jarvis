# Black Prince Universal Embodiment System

UES-0 establishes the body inventory, control contract, pose authority and verification path for the existing Black Prince character. It changes no mesh topology, weights, animation, expression, materials or source Blender asset. The approved R6 sequence and archived BP8 diagnostics remain separate from the generated articulation proof.

## Body representations

| Representation | Source and ownership | Mapping |
| --- | --- | --- |
| Visual and deformation body | The hash-pinned Master owns the rig, weights, shape deltas, textures, materials and existing corrective mechanisms. Blender is the authoring and inspection tool. | Each saved bone has a canonical binding. The preview projects the committed local rotation to that bone's pose basis on the Blender UI thread. The original animation path is restored when preview ends. |
| Physical and kinematic body | The portable manifest and FK backend expose the current rigid rest hierarchy and landmarks. A future backend will own collision proxies, mass, inertia and simulated contacts after measurement. | Rigid transforms map into canonical IDs. Visible helpers can follow the transform hierarchy without becoming simulated rigid bodies or independently actuated anatomical joints. |
| Canonical motor-control body | One MotorAuthority owns command execution, committed pose revisions and recovery. | Only explicitly supported joints accept motion objectives. Anatomical names, Blender names and the archived VRM humanoid mapping have separate identities. A renderer receives a committed snapshot through a renderer-specific adapter. |

The [canonical manifest](capabilities/ues_body_v1.json) contains 166 stable IDs, parent bindings, names, rest transforms, axis bases, rig-space lengths, classification, deformation weighting evidence, region relationships, visual shape inventory and ten skeletal landmarks. It recovers 53 VRM 1.0 and 53 VRM 0.x bindings from authenticated archival metadata. The Blender generator checks the pinned Master and historical inventory against the source backup before using the historical metadata. Archived controller modes and ranges have explicit provenance. The 14 diagnostic actuators expose three local rotation axes and a 12° reference-pose excursion bound. Anatomical degrees of freedom, mechanical limits, proxy radii and inertial parameters remain unmeasured. Existing shape keys and drivers are inventoried as capabilities for authoring and inspection. The controller has no expression execution path in UES-0.

## Responsibilities

| Module | Responsibility and interface | UES-0 status |
| --- | --- | --- |
| Canonical anatomy | Stable body IDs, region membership, binding and measured parameter provenance. | Inventory and versioned manifest. |
| Skeletal articulation | Compose local rotations with parent transforms, returning rig-space pose and landmark transforms. | Portable FK with native Blender comparison. |
| Joint actuation and constraints | Validate requested joints, frame, units and constraints. Translate admissible objectives into a candidate pose. | Bounded pose preview. No anatomical range qualification. |
| Muscle-inspired deformation | Calibrate pose-dependent correctives and distribute twist through the visual mapping. | Existing rig, morphs and helpers preserved. New corrective rules deferred. |
| Soft tissue and skin | Validate contour and volume under motion. Apply the smallest verified deformation layer needed. | Binding and shape inventory. New deformation deferred. |
| Body awareness and sensory feedback | Return coherent joint and pose snapshots, progress, residuals and later contact sensor observations. | Revisions, status and solved-rigid-pose feedback. Physical sensing deferred. |
| Physical interaction and collision | Provide coarse body and garment proxies, continuous contact queries, penetration evidence and reachability. | Canonical skeletal landmark IDs only. Collision objectives fail explicitly. |
| Whole-body coordination | Select compatible objectives, balance support and resolve priorities across chains. | Independent branch commands checked and committed atomically. Whole-body coordination deferred. |
| Motor planning and trajectory generation | Convert objectives to bounded time-varying movement, with dynamics and continuity checks where needed. | Deterministic instantaneous proof. No trajectory generator or animation presets. |
| Facial and physiological control | Translate expression, viseme, breathing and gaze intent into calibrated rig or morph channels. | Existing facial assets preserved and recorded. Execution deferred. |
| Secondary physics | Run calibrated hair, garment and accessory response through visual bindings. | Helper hierarchy inventoried. Simulation deferred. |
| Digital nervous system | Coordinate execution, feedback, cancellation, recovery and sensor-derived adjustments using one pose writer. | Command lifecycle, ownership, atomic publication, reset and cancellation. No independent background service. |
| Cognitive and behavioural integration | Translate semantic intent into allowlisted objectives. Keep LLM and expression planners outside pose publication. | Typed objectives form the intended boundary. No Jarvis connection or autonomous movement. |
| Runtime resource management | In a future integration, reuse Jarvis RuntimeManager and ResourceManager for admission, lifecycle, budget and rendering quality. Preserve cancellation or safe fallback across suspension. | Offline benchmarks only. No extra manager, resident runtime, application startup or production dependency change. |

## Command and state model

The wire contracts are versioned separately for [commands](ues/schemas/command.v1.json), [snapshots](ues/schemas/state.v1.json) and [execution and control](ues/schemas/execution.v1.json). Rig space is right-handed with +Z up and −Y forward and positions in metres. Rotations use unit quaternions in xyzw order. Joint deltas are post-bind, local rotations. Rotation angles are radians in the canonical interface. The Lab display uses degrees. Snapshots carry a revision and a process-local monotonic timestamp in nanoseconds. Compare those timestamps within the same process and session. Validate finite inputs, known IDs, unit rotations, capability support and objective ownership before publication.

A caller submits an ID and objectives. The authority reserves execution, validates the request, invokes the backend and publishes the full pose once if ownership still holds. Feedback can be accepted, executing, reached, limited, unreachable, cancelled or failed. Cancellation removes the right to publish a late result. Reset restores bind and creates a new committed snapshot. Future semantic adapters may request validated contact, relative anatomical, posture, expression or physical constraints. Reserved objectives fail explicitly in this release. Command priority is represented. Arbitration and preemption across several active commands are deferred.

The reference backend solves a local rotation, a rig-space orientation or a position of a point rigidly attached to a supported segment. Mixed objectives across independent branches can share a command. It cannot translate a root or solve a multi-link target. Conflicting objectives or moving ancestor dependencies are explicit failures. The result supplies rigid pose and execution evidence. It does not imply deformation quality or a natural gesture.

## Publication and pose states

- **Bind pose** is the immutable rest hierarchy. UES Reset returns here.
- **Retarget calibration** is a separate future asset with its own reference, scale and axes. No calibration is selected.
- **Runtime idle** is an explicit future body-state product capability. UES-0 does not define a natural idle or repurpose the authored R6 neutral frames as its calibration.
- **Historical playback** uses its verified original actions and slots. UES-0 pauses playback while it owns the preview and returns control to the legacy tools on exit.

Publication stores a verified recipe. It reopens both pinned assets independently, then launches the Lab on disposable copies with isolated Blender settings and auto-execution off. Ordinary saves land in the disposable session. Owner annotations are external JSON. The current active Lab had owner-saved bytes different from the archive binding. The launcher uses the hash-pinned BP8 archive and preserves the owner's active file. The mechanism protects normal use through the launcher. Direct manual access to, or explicit Save As over, a source remains governed by the project protocol.

## Phased roadmap and gates

| Stage | Scope | Decision evidence |
| --- | --- | --- |
| UES-0 | Inventory, wire contracts, pose authority, generated FK, isolated Lab and native technology evaluation. | Exact inherited playback, independently reopened Lab and owner inspection. |
| UES-1 proposed | Calibrate existing skeleton axes and bind-to-reference mapping. Compare native authoring constraints and a lightweight headless solver on one bounded cross-region reach with an independently sourced human movement reference. | Per-frame target, continuity, supported degrees of freedom and deformation evidence, held-out target, resource use and owner review. Stop before adopting an engine or changing the rig. |
| Later | Add scoped deformation and twist layers, then support and contact. Introduce physical proxies, terminal effectors and coordination only with measured calibration and realistic human-reference tests. | Compare current and revised rigs using the same reference, intact R6, native load and failure behavior, owner approval by scope. |
| Later | Calibrate face, gaze, breathing and secondary motion. Adapt the same committed pose to Qt and verify asset budget, skinning, morphs, timing and resource pressure before connecting intent. | End-to-end offline and opt-in desktop checks. Record CPU, GPU, working set, private bytes and suspension recovery in representative workloads. |

Keep the deform rig and author workflows stable while testing a non-deforming control layer beside them. If evidence shows a localized volume or topology defect, correct it in the existing visual rig after a separate phase is approved. Consider a broader control redesign only when calibration or retargeting repeatedly fails across valid human references. M1.1-C-R2 and gesture-specific correction remain paused. Shoulder twisting and high-elevation volume loss, garment gaps, six deep-elbow compression cases and prior BP8 failures remain in the record. Anatomical qualification and promotion require independent automated evidence and explicit owner visual approval.

See the [technology evaluation](staging/UES-0/verification/technology.md), the [owner handoff](staging/UES-0/README.md) and the [development protocol](DEVELOPMENT.md).

