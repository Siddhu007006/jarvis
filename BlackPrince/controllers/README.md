# Controller contracts

The current upper-limb adapter lives in `movement_lab/black_prince_movement_lab/motion.py`. It is a diagnostic controller for the verified Master skeleton and corrective basis. Its input is degrees or a bounded normalized combination value, with independent L and R settings. Each control declares its limits and reset value. It includes paired clavicle and shoulder, elbow hinge, forearm rotation, wrist flexion and deviation, digit articulation, approximate thumb opposition, and MCP-based cupping. Optional proportional forearm helper distribution is diagnostic. Shoulder morph values are evaluated from the current pose and the skin-to-garment seam during live controls. The authored reference sequences use their original keyframes.

For a new region, add a capability record and a region descriptor, provide an adapter with control metadata, reset, apply-pose, pose-observation and case-evaluation functions, then wire the region's controller identifier into the Lab. The owner report records degrees/configuration and frame. Keep authored animation, interactive controls and functional motor policy separable. Limit or report anatomically unsupported axes. Regress the upper-limb controller when shared bones or shape keys change.

The current other-region entries are inspection views only.
