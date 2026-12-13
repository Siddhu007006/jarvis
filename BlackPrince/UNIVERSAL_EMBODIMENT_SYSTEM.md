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

## UES-1 continuous physical control

The owner approved the UES-0 foundation after representative manual controls, reset, and exit were verified. [Owner closure and evidence scope](staging/UES-1/UES-0-closure.md).

The UES-1 `Move` contract wraps the existing typed joint and frame goals. It adds explicit local chains, body-relative reference segments, diagnostic constraints, preferred local posture, speeds and priority weights. Targets may address the same body in multiple regions. The motion executor owns an active command and feeds local quaternion samples through the existing UES-0 Motor. There is one writer for committed state. A second owner is rejected. The Blender preview restores saved action, slot and pose state when it relinquishes ownership.

The solver uses the existing canonical transforms and a bounded damped least-squares adapter around NumPy LAPACK. It composes all requested task residuals, starts from current or preferred posture, validates the configured chains and clips the search to the diagnostic envelope. Endpoints are checked against 0.5 mm and 0.25° residual tolerances. A no-solution result means the bounded local planner did not find a feasible solution for that request. Priority weights guide the solver; all submitted required objectives still need to pass. This phase has no global search, collision detour solver or strict lexicographic preemption.

Execution uses quintic curves in local rotation-vector coordinates with continuous position, velocity and acceleration at admitted retarget boundaries. Bernstein control hulls bound the entire curve before execution. Caller-clocked ticks cap each advancement at 50 ms to avoid catch-up jumps. Pause and cancel brake under the current constraints, using the remainder of the certified curve when an earlier stop cannot be certified. An infeasible retarget leaves the active plan intact. Reset is an explicit bind operation after motion has stopped. Feedback reports command identity, progress, revision, residuals and signed clearances.

The 14 original diagnostic actuators remain enabled. Each axis component is bounded to ±6° in the local post-bind rotation vector. Uncharacterized anatomical joints, elbow and knee modes, physical joint limits, calibrated geometry and dynamic forces remain outside this stage. Position goals target points attached to the chosen segment, with motion transferred through the specified supported ancestors. No animation clip participates in the generated solution.

Physical constraints begin with attached probes, a static rig-space plane, and two-probe separation. A contact goal combines a point-on-plane objective with that plane's clearance. A conservative swept check certifies selected probe clearances over the entire proposed curve, allowing the stated 0.5 mm numerical margin. It rejects blocked or unresolved intervals and reports a reason. The interface can represent future self or environmental colliders. The initial implementation provides no body or clothing collider set, real contact forces, friction, balance or support transfer.

### Backend decision

| Candidate | Verified evidence | Decision |
| --- | --- | --- |
| Native Blender FK/IK | Installed 5.3, evaluated the native full rig and verified an in-memory two-bone IK target. | Use for authoring, deformation comparison and owner review. The portable controller has no bpy dependency. |
| NumPy | Available in both Windows project Python and Blender's packaged interpreter. UES-0 verified FK parity, and UES-1 measured 30 bounded planning calls and 614 ticks. | Use available numerical primitives for the small constrained control problem. Keep existing canonical FK and pose writing. |
| Official MuJoCo bindings | UES-0 compiled a 166-body fixture in isolated Windows CPython 3.12, with native FK measured. The fixture had no anatomical collision or dynamics calibration. | Keep as a candidate for calibrated contact and physics. No engine dependency for the Lab. |
| Mink with MuJoCo | UES-0 exercised three simultaneous fixture objectives. Mink was available in the isolated environment and absent from Blender's packaged interpreter. | Defer until the added solver, setup and process boundary are justified by a calibrated task. |
| Qt and VRM | A one-joint scene-node transport witness rendered. Default Qt shutdown reproduced the timeout and a process-only basic-loop test exited cleanly. | Preserve the existing renderer. Require repeatable lifecycle and Black Prince visual binding evidence before a desktop integration decision. |

[NumPy least squares](https://numpy.org/doc/stable/reference/generated/numpy.linalg.lstsq.html) · [Mink project](https://github.com/kevinzakka/mink) · [Qt scene graph](https://doc.qt.io/qt-6/qtquick-visualcanvas-scenegraph.html) · [Actual UES-1 measurements](staging/UES-1/verification/README.md).

### UES-1 gate and future work

The UES-1 stage adds generated motion controls to a disposable copy of the existing Movement Lab. The authoritative assets, owner-saved Lab, UES-0 package and historical tests remain preserved. The owner can review two simultaneous targets, live updates, velocity settings, constrained contact, cancellation and restoration. Owner approval is required before proceeding to a separate measured anatomical calibration, collision envelope or runtime deployment unit. [Movement Lab handoff](staging/UES-1/README.md).

## UES-2.0 experimental anatomical layer

The owner approved formal closure of the seven observed UES-1 diagnostics. [Scoped closure](staging/UES-1/UES-1-closure.md).

The staged UES-2.0 framework compiles named joint coordinates, convex range constraints and linear support couplings into the same existing pose authority. It adds renderer-independent deformation signals and a Blender-only mesh investigation adapter. Experimental profile data may enter the disposable Lab. Controller promotion and anatomical qualification retain separate owner gates. [Anatomical framework](staging/UES-2.0/FRAMEWORK.md) · [Region roadmap](staging/UES-2.0/ROADMAP.md) · [Owner review](staging/UES-2.0/README.md).
