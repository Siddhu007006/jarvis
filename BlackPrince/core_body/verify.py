"""Independent Blender verification of the staged core-body controls."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import bpy
import numpy as np

from BlackPrince.core_body.profile import CoreGoal, CoreMotor
from BlackPrince.core_body.surface import CoreBreathingSurface
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.hand23.surface import mirror
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates


def main():
    anatomy = load_anatomy()
    assert sha(Path(bpy.data.filepath)) == anatomy.source_sha256
    rig = DETACH(bpy.context.scene)
    body, cloth = (bpy.data.objects[name] for name in ("body", "cloth1"))
    motor = CoreMotor(anatomy)
    surface = CoreBreathingSurface(rig, (body, cloth))
    for mesh,_ in surface.channels:
        for shape in mesh.data.shape_keys.key_blocks:
            shape.value = 0.

    def apply():
        mirror(rig, motor.rig_frame())
        surface.update(motor)
        bpy.context.view_layer.update()

    def run(goal, **opts):
        result = motor.submit("core-verify", goal.compile(**opts))
        assert result.status == "accepted", result
        count = 0
        while motor.active and count < 180:
            result = motor.tick(1./30.)
            apply()
            count += 1
        assert result.status == "reached", result
        return {mesh.name: coordinates(mesh) for mesh in (body, cloth)}, count

    records = {}
    try:
        apply()
        baseline = {mesh.name: coordinates(mesh).copy() for mesh in (body, cloth)}
        poses = (
            ("held_breath", CoreGoal(breath=.85), {}),
            ("chest_and_spine", CoreGoal(chest_deg=(-4., 3., 0.), spine_deg=(7., -3., 2.)), {"head_deg": (4., 0., -3.)}),
            ("left_hip", CoreGoal(left_hip_deg=(13., 3., 2.)), {}),
            ("right_hip", CoreGoal(right_hip_deg=(13., 3., 2.)), {}),
            ("coupled", CoreGoal(chest_deg=(3., -2., 1.), spine_deg=(-6., 3., -1.), pelvis_deg=(3., 4., 0.),
                                 left_hip_deg=(10., 4., 0.), right_hip_deg=(-5., 6., 2.), breath=.52),
             {"neck_deg": (4., 2., 2.), "head_deg": (-8., 7., 0.)}),
        )
        for name, goal, options in poses:
            motor.reset("core-verify")
            apply()
            evaluated, ticks = run(goal, **options)
            deltas = {k: np.linalg.norm(value - baseline[k], axis=1) for k, value in evaluated.items()}
            assert all(np.isfinite(d).all() and d.max() > .0003 for d in deltas.values()), name
            if name == "held_breath":
                active = np.flatnonzero(deltas["body"] > 1.e-8)
                assert np.all((baseline["body"][active, 2] > 1.175) & (baseline["body"][active, 2] < 1.445))
                assert motor.state.pose.transforms["joint.chest"] == motor.kinematics.anatomy.bind["joint.chest"]
            records[name] = {k: {"peak_mm": round(float(d.max())*1000., 3),
                                 "vertices_above_0_1_mm": int(np.count_nonzero(d > .0001))}
                             for k, d in deltas.items()}
            records[name]["ticks"] = ticks
        motor.reset("core-verify")
        apply()
        assert all(np.array_equal(coordinates(mesh), baseline[mesh.name]) for mesh in (body, cloth))
        dest = Path(__file__).resolve().parents[1] / "staging/UES-Core/verification/native_core.json"
        atomic_json(dest, {"schema": "mk37.ues.core_body_verification/1", "source_sha256": anatomy.source_sha256,
                           "cases": records, "exact_neutral": True, "owner_visual": "NOT TESTED"})
        print("CORE_BODY_NATIVE", records, flush=True)
    finally:
        surface.close()


if __name__ == "__main__":
    main()
