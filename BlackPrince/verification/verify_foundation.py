"""Independently reopen, bind and verify the consolidated Blender assets."""
import hashlib
import json
import sys
from pathlib import Path

import bpy
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_sources import inspect, digest, sha, action_info

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "verification"
HISTORY = VERIFY / "historical" / "BP8"
MASTER = ROOT / "BlackPrince_Master.blend"
LAB = ROOT / "BlackPrince_MovementLab.blend"
SOURCE = ROOT / "backups" / "sources" / "BlackPrince_hands_test_2.blend"
ANIM = ROOT / "animations"
PRODUCTION = {"BP7 Upper Limb Motion", "bodyAction", "T-Pose"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def store(path, data):
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(path)


def open_blend(path):
    if not path.is_file():
        raise FileNotFoundError(path)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)


def character(data):
    shared = ("bones", "vrm", "character_transforms", "materials", "rig_constraints")
    return {k: data[k] for k in shared} | {
        "meshes": {name: {k: v for k, v in mesh.items() if k not in {"animation", "morph_animation"}}
                   for name, mesh in data["meshes"].items()},
        "packed_images": {name: img["packed_sha256"] for name, img in data["images"].items()},
    }


def sample(scene, frame):
    scene.frame_set(frame)
    bpy.context.view_layer.update()


def evaluated_hashes():
    sc = bpy.context.scene
    rig = bpy.data.objects["Armature"]
    base_meshes = [o for o in sc.objects if o.type == "MESH" and not o.name.startswith("BP8 ")]
    return_rows = []
    for frame in range(1, 338):
        sample(sc, frame)
        graph = bpy.context.evaluated_depsgraph_get()
        pose = np.asarray([list(row) for b in rig.pose.bones for row in b.matrix], dtype=np.float32)
        coords = {}
        for ob in base_meshes:
            vertices = ob.evaluated_get(graph).data.vertices
            values = np.empty(len(vertices) * 3, dtype=np.float32)
            vertices.foreach_get("co", values)
            coords[ob.name] = hashlib.sha256(values.tobytes()).hexdigest()
        return_rows.append([hashlib.sha256(pose.tobytes()).hexdigest(), coords])
    return return_rows


def on(owner, name):
    anim = owner.animation_data_create()
    anim.action = bpy.data.actions[name]
    slots = [s for s in anim.action.slots if s.target_id_type == owner.id_type]
    if len(slots) != 1:
        raise RuntimeError(f"{name} has no single slot for {owner.id_type}")
    anim.action_slot = slots[0]
    unresolved = []
    for layer in anim.action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(slots[0])
            if bag:
                for curve in bag.fcurves:
                    try:
                        owner.path_resolve(curve.data_path)
                    except ValueError:
                        unresolved.append(curve.data_path)
    return sorted(set(unresolved))


def approved_binding():
    return {
        "rig": on(bpy.data.objects["Armature"], "BP7 Upper Limb Motion"),
        "body_object": on(bpy.data.objects["body"], "bodyAction"),
        "shape_keys": on(bpy.data.objects["body"].data.shape_keys, "bodyAction"),
    }


def verify_bp8():
    sc = bpy.context.scene
    rig = bpy.data.objects["Armature"]
    shape = bpy.data.objects["body"].data.shape_keys
    with np.load(HISTORY / "baked_channels.npz") as data:
        bones = [rig.pose.bones[name] for name in data["bone_names"].tolist()]
        keys = [shape.key_blocks[name] for name in data["key_names"].tolist()]
        rotations, weights = data["quaternions"], data["weights"]
    markers = [(marker.frame, marker.name) for marker in sc.timeline_markers]
    clips = load(ROOT / "movement_lab" / "clips.json")["catalog"]
    assert len(clips) == 294 and len(markers) == len(clips)
    assert set(markers) == {(c["start"], f"{c['side']} {c['title']}") for c in clips}
    assert list(range(1, len(rotations)+1)) == [frame for c in clips for frame in range(c["start"], c["end"]+1)]
    maximum = 0.0
    for index, expected in enumerate(rotations):
        sample(sc, index + 1)
        q = np.asarray([tuple(b.rotation_quaternion) for b in bones], dtype=np.float32)
        assert np.all(np.isfinite(q)) and np.max(abs(np.linalg.norm(q, axis=1)-1)) < 1e-4, index+1
        observed = np.asarray([key.value for key in keys])
        same = np.minimum(np.linalg.norm(q - expected, axis=1), np.linalg.norm(q + expected, axis=1))
        error = max(float(np.max(same)), float(np.max(abs(observed - weights[index]))))
        assert error <= 1e-5, (index+1, error)
        maximum = max(maximum, error)
    return {"clips": len(clips), "frames": len(rotations), "max_baked_channel_error": maximum}


def verify_libraries(expected):
    output = {}
    for file, expected_names in (
        (ANIM / "authored_actions.blend", PRODUCTION),
        (ANIM / "diagnostics" / "historical_actions.blend", set(expected) - PRODUCTION),
    ):
        open_blend(file)
        assert not bpy.data.objects and not bpy.data.meshes
        actual = {a.name: action_info(a) for a in bpy.data.actions}
        assert set(actual) == expected_names
        assert all(info == expected[name] for name, info in actual.items()), file.name
        output[file.name] = {"sha256": sha(file), "curve_and_slot_matches": sorted(actual)}
    return output


def main():
    open_blend(SOURCE)
    source = inspect()
    source_missing = approved_binding()
    assert not source_missing["rig"] and not source_missing["shape_keys"], source_missing
    baseline = evaluated_hashes()
    print("R6_SAMPLES", len(baseline), flush=True)
    open_blend(MASTER)
    master = inspect()
    assert character(master) == character(source), "Master rig, inputs or character data changed"
    assert set(master["actions"]) == PRODUCTION and all(master["actions"][n] == source["actions"][n] for n in PRODUCTION)
    assert master["rig_animation"] == source["rig_animation"]
    assert master["scene"] == source["scene"]
    assert evaluated_hashes() == baseline, "Master changed R6 playback"
    print("MASTER_EXACT", len(baseline), flush=True)
    open_blend(LAB)
    lab = inspect()
    assert character(lab) == character(master), "Lab and Master character do not match"
    assert sha(LAB) == load(HISTORY / "automated_qualification.json")["asset_sha256"]
    bp8 = verify_bp8()
    print("LAB_BP8", bp8, flush=True)
    assert approved_binding() == source_missing
    assert evaluated_hashes() == baseline, "Lab changed R6 playback"
    libraries = verify_libraries(lab["actions"])
    report = {
        "status": "PASS", "blender": bpy.app.version_string, "r6_frames": len(baseline),
        "mesh_and_pose_mismatch_frames": {"master": [], "lab": []},
        "rig_geometry_weights_correctives_mapping_fingerprint": digest(character(master)),
        "source_sha256": source["sha256"], "master_sha256": master["sha256"], "lab_sha256": lab["sha256"],
        "inherited_unresolved_action_paths": source_missing,
        "bp8_reopen": bp8, "animation_libraries": libraries,
    }
    store(VERIFY / "consolidation_regression.json", report)
    store(ROOT / "movement_lab" / "binding.json", {
        "master": report["master_sha256"], "lab": report["lab_sha256"],
        "character": report["rig_geometry_weights_correctives_mapping_fingerprint"],
    })
    print("FOUNDATION_VERIFIED", json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
