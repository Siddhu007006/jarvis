# Black Prince digital body architecture

Black Prince is Jarvis's full-character embodiment. Each region adds measured control and feedback to the same physical character. Authored motions remain available where procedural control is incomplete or a known choreography is desirable.

| Layer | Owns | Interface and authority |
| --- | --- | --- |
| Physical anatomy | Bone hierarchy, neutral pose, functional joint axes, side symmetry, skin bindings, contact pads | Cumulative Blender asset and versioned bind fingerprint. Region manifests declare the supported degrees of freedom and their units. |
| Deformation and soft tissue | Geometry, skinning, bounded corrective shapes and pose-surface feedback | Consume skeletal pose and garment-landmark relationships. Return evaluated skin and deform measurements. R6 preserved. M1.1 adds a local residual inside the armhole. |
| Joint and physical interaction controllers | Bounded joint commands, target reach, geometric contact and motion stops | Match semantic anatomy IDs to the bind skeleton, solve under joint limits, apply to the rig. Report actual accepted pose, clearance and unmet targets. M1.1 implements upper limbs in Blender. |
| Motor command and feedback | Typed requests, coordinate and time conventions, terminal and partial outcomes | Portable versioned data. Current Blender controller accepts a pose plus optional world-space wrist/grip/contact targets and returns a measured result. Scheduling, arbitration and hard realtime control remain future work. |
| Procedural behavior and animation blending | Multi-step movement selection, blends, cancellation points, fallback authored gestures | Consume measured motor ability and use declared supported outcomes. Keep authored sequences, procedural commands and physics recipes separately identified. M1.1 verifies individual commands and sampled approaches. |
| Cognitive integration | Translate contextual Jarvis intents into safe, meaningful motion requests | Cognitive layer proposes typed intents. Motor authority checks capability, safety envelope and current state. No direct arbitrary bone execution by the language model. |
| Desktop runtime and resource management | Rendering, animation-clock and physics budgets, suspension, lifecycle and telemetry | Commands and typed feedback remain independent of Blender UI and renderer integration. ResourceManager determines runtime admission where applicable. No runtime or production routing change is included in M1.1. |

## Development sequence

1. Preserve cumulative R6/BP8 evidence and verify asset identity on every handoff.
2. M1.1 tests shoulder deformation, reach, body/garment barriers, object and bilateral contact. Extend the existing Movement Lab and stop for manual review. Any missing reach or contact remains visible in status.
3. Refine rejected upper-limb cases and confirm accepted limitations. Approve and consolidate before moving to another region.
4. Plan head and neck, eyes/face, torso/breathing, lower body and coordinated balance as separate approved phase units. Each requires live controls, new-region verification and prior-region regression.
5. Qualify integrated secondary motion and runtime budgets after the required skeletal and deformation contracts exist. Project physics and cognition around measured behaviors, with authored fallbacks where available.

See the phase registry and `DEVELOPMENT.md` for owner acceptance and promotion. Exact sampled outcomes do not establish continuous collision detection, grasp forces, visual approval or safe autonomous motor control.
