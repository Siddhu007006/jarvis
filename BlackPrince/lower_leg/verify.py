"""Evaluate the staged knees on a read-only open of the pinned Master."""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bpy
from mathutils.bvhtree import BVHTree
import numpy as np

from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.hand23.surface import mirror
from BlackPrince.lower_leg.profile import GUIDES, KNEES, LowerLegMotor
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates, group_weights
from BlackPrince.ues2.deformation import Surface


STAGE = Path(__file__).resolve().parents[1] / "staging/UES-2.12"


def clothing_candidates(positions, faces):
    trees = []
    for name in ("body", "cloth1"):
        xyz = positions[name]
        centroids = xyz[faces[name]].mean(axis=1)
        subset = faces[name][(centroids[:, 2] > .30) & (centroids[:, 2] < .94)]
        trees.append(BVHTree.FromPolygons(xyz.tolist(), subset.tolist(), all_triangles=True))
    return len(trees[0].overlap(trees[1]))


def main():
    source = load_anatomy()
    source_hash = sha(Path(bpy.data.filepath))
    if source_hash != source.source_sha256:
        raise ValueError("Open the pinned Master to verify the staged knee profile.")
    rig = DETACH(bpy.context.scene)
    objs = {name: bpy.data.objects[name] for name in ("body", "cloth1")}
    motor = LowerLegMotor(source)

    def apply():
        mirror(rig, motor.rig_frame())
        bpy.context.view_layer.update()
        return {name: coordinates(obj) for name, obj in objs.items()}

    rest = apply()
    faces = {name: triangles(obj) for name, obj in objs.items()}
    bind = motor.state.pose.transforms
    knee_surfaces = {}
    for side, knee in zip(("L", "R"), KNEES, strict=True):
        weights = group_weights(objs["body"], {f"leg_Upper_{side}", f"leg_Lower_{side}"})
        local = (weights >= .10) & (abs(rest["body"][:, 2] - bind[knee].position_m[2]) < .12)
        patch_faces = faces["body"][np.any(local[faces["body"]], axis=1)]
        knee_surfaces[knee] = Surface(rest["body"], patch_faces)
    baseline_overlap = clothing_candidates(rest, faces)
    results = {}
    failure = None
    current_case = "neutral"
    try:
        for name, (goal, core) in GUIDES.items():
            current_case = name
            motor.reset("knee-verify")
            apply()
            feedback = motor.submit("knee-verify", goal.compile(core=core))
            assert feedback.status == "accepted", feedback
            ticks = 0
            feet = ("joint.left_foot", "joint.right_foot")
            last = np.array([motor.state.pose.transforms[foot].position_m for foot in feet])
            peak_step = 0.
            peak = {key: 0. for key in KNEES}
            minimum = {key: 1. for key in KNEES}
            while motor.active:
                assert ticks < 150
                feedback = motor.tick(1. / 30.)
                positions = apply()
                current = np.array([motor.state.pose.transforms[foot].position_m for foot in feet])
                peak_step = max(peak_step, float(np.linalg.norm(current - last, axis=1).max()))
                last = current
                for key, surface in knee_surfaces.items():
                    metrics = surface.compare(positions["body"])
                    peak[key] = max(peak[key], metrics["max_displacement_m"])
                    minimum[key] = min(minimum[key], metrics["edge_ratio_min"])
                ticks += 1
            assert feedback.status == "reached" and peak_step < .075, feedback
            active = set(k for k, value in zip(KNEES, (goal.left_deg, goal.right_deg), strict=True) if value is not None)
            assert all(peak[k] > .004 for k in active), peak
            results[name] = {
                "ticks": ticks, "peak_step_m": peak_step,
                "knee_angles_deg": motor.kinematics.anatomy.knees(motor.state),
                "peak_skin_displacement_m": peak,
                "minimum_skin_edge_ratio_over_sweep": minimum,
                "lower_body_cloth_bvh_candidates": clothing_candidates(positions, faces),
                "foot_travel_m": {foot: float(np.linalg.norm(last[i] - bind[foot].position_m))
                                  for i, foot in enumerate(feet)},
            }
        current_case = "reset"
        motor.reset("knee-verify")
        restored = apply()
        assert all(np.array_equal(rest[name], restored[name]) for name in objs)
    except Exception as error:
        failure = {"case": current_case, "error": f"{type(error).__name__}: {error}"}
    atomic_json(STAGE / "verification/native.json", {
        "status": "PASS" if failure is None else "FAIL", "failure": failure, "source_sha256": source_hash,
        "baseline_lower_body_cloth_bvh_candidates": baseline_overlap, "cases": results,
        "skin_cloth_qualification": "MEASURED CANDIDATES ONLY", "exact_reset": failure is None,
    })
    if failure:
        raise RuntimeError(failure)
    print("UES-2.12 verified knees and exact evaluated reset.")


if __name__ == "__main__":
    main()
