"""Inspect Blender sources without changing the loaded files."""
import hashlib
import json
import os
import sys
from pathlib import Path

import bpy


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def plain(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bpy.types.ID):
        return [value.id_type, value.name]
    if hasattr(value, "to_dict"):
        return {k: plain(v) for k, v in value.to_dict().items()}
    try:
        return [plain(v) for v in value]
    except TypeError:
        return getattr(value, "name", type(value).__name__)


def props(item):
    result = {}
    for prop in item.bl_rna.properties:
        if prop.identifier in {"rna_type", "name", "is_valid", "error_location", "error_rotation", "execution_time"}:
            continue
        if prop.type != "COLLECTION":
            result[prop.identifier] = plain(getattr(item, prop.identifier))
    return result


def constraints(items):
    return [{"name": c.name, **props(c)} for c in items]


def curves(items):
    return [{
        "path": f.data_path, "index": f.array_index, "extrapolation": f.extrapolation,
        "auto_smoothing": f.auto_smoothing, "muted": f.mute, "group": f.group.name if f.group else None,
        "keys": [[plain(k.co), plain(k.handle_left), plain(k.handle_right), k.handle_left_type, k.handle_right_type,
                  k.interpolation, k.easing, k.amplitude, k.back, k.period, k.type] for k in f.keyframe_points],
        "samples": [plain(p.co) for p in f.sampled_points],
        "modifiers": [{"type": m.type, **props(m), "coefficients": plain(getattr(m, "coefficients", [])),
                       "control_points": [props(p) for p in getattr(m, "control_points", [])]} for m in f.modifiers],
    } for f in items]


def action_info(action):
    details, slots = [], {}
    for slot in action.slots:
        slots[slot.identifier] = {"handle": slot.handle, "target_type": slot.target_id_type, "channels": []}
    ids = {slot.handle: slot.identifier for slot in action.slots}
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                rows = curves(bag.fcurves)
                key = ids[bag.slot_handle]
                details.append([layer.name, strip.type, key, rows])
                slots[key]["channels"].extend([[f["path"], f["index"], len(f["keys"])] for f in rows])
    timing = [list(action.frame_range), list(action.curve_frame_range), action.use_frame_range, action.use_cyclic]
    return {"range": timing[0], "slots": slots, "curve_sha256": digest([timing, details])}


def animation(owner):
    anim = owner.animation_data
    if not anim:
        return None
    return {
        "action": anim.action.name if anim.action else None,
        "slot": anim.action_slot.identifier if anim.action_slot else None,
        "drivers": [{
            "path": f.data_path, "index": f.array_index, "type": f.driver.type, "expression": f.driver.expression,
            "variables": [[v.name, v.type, [props(t) for t in v.targets]] for v in f.driver.variables],
        } for f in anim.drivers],
        "nla": [{"name": tr.name, "muted": tr.mute, "strips": [{
            "name": s.name, "action": s.action.name if s.action else None,
            "slot": s.action_slot.identifier if s.action_slot else None,
            "range": [s.frame_start, s.frame_end], "blend": s.blend_type,
        } for s in tr.strips]} for tr in anim.nla_tracks],
    }


def mesh(ob):
    data = ob.data
    weights = []
    counts = {}
    for v in data.vertices:
        row = sorted((ob.vertex_groups[g.group].name, g.weight) for g in v.groups)
        weights.append(row)
        for name, weight in row:
            if weight > 1e-7:
                counts[name] = counts.get(name, 0) + 1
    data.calc_loop_triangles()
    shapes = data.shape_keys
    return {
        "vertices": len(data.vertices), "edges": len(data.edges), "faces": len(data.polygons),
        "triangles": len(data.loop_triangles), "weight_counts": counts,
        "topology": digest([[list(e.vertices) for e in data.edges], [list(p.vertices) for p in data.polygons]]),
        "coordinates": digest([list(v.co) for v in data.vertices]), "weights": digest(weights),
        "uvs": digest({uv.name: [plain(loop.vector) for loop in uv.uv] for uv in data.uv_layers}),
        "morphs": {key.name: {
            "xyz": digest([list(v.co) for v in key.data]), "limits": [key.slider_min, key.slider_max],
            "relative": key.relative_key.name if key.relative_key else None, "vertex_group": key.vertex_group,
        } for key in shapes.key_blocks} if shapes else {},
        "modifier_stack": [[m.name, m.type, props(m)] for m in ob.modifiers],
        "materials": [m.name for m in data.materials],
        "material_faces": digest([[p.material_index, p.use_smooth] for p in data.polygons]),
        "animation": animation(ob), "morph_animation": animation(shapes) if shapes else None,
    }


def vrm(arm):
    def mapping(human_bones):
        return {getattr(name, "value", str(name)): bone.node.bone_name
                for name, bone in human_bones.human_bone_name_to_human_bone().items() if bone.node.bone_name}

    def expressions(items):
        return {str(name): {
            "morphs": [[plain(b.node.bpy_object), b.index, b.weight] for b in x.morph_target_binds],
            "materials": [[plain(b.material), b.type, plain(b.target_value)] for b in x.material_color_binds],
            "uv_transforms": [[plain(b.material), plain(b.scale), plain(b.offset)] for b in x.texture_transform_binds],
            "binary": x.is_binary, "overrides": [x.override_blink, x.override_look_at, x.override_mouth],
        } for name, x in items.items()}

    extension = arm.data.vrm_addon_extension
    v1 = extension.vrm1
    return {
        "version": extension.spec_version,
        "humanoid_vrm1": mapping(v1.humanoid.human_bones),
        "humanoid_vrm0": {b.bone: b.node.bone_name for b in extension.vrm0.humanoid.human_bones if b.node.bone_name},
        "expressions_vrm1": expressions(v1.expressions.all_name_to_expression_dict()),
        "expression_groups_vrm0": [{"name": x.name, "preset": x.preset_name,
            "binds": [[plain(b.mesh.bpy_object), b.index, b.weight] for b in x.binds]}
            for x in extension.vrm0.blend_shape_master.blend_shape_groups],
        "look_at": props(v1.look_at),
        "springs_vrm1": [{"name": s.vrm_name, "center": s.center.bone_name,
            "joints": [[j.node.bone_name, j.stiffness, j.drag_force, j.hit_radius, j.gravity_power, plain(j.gravity_dir)]
                       for j in s.joints],
            "collider_groups": [g.collider_group_name for g in s.collider_groups]} for s in extension.spring_bone1.springs],
        "colliders_vrm1": len(extension.spring_bone1.colliders),
        "secondary_vrm0": len(extension.vrm0.secondary_animation.bone_groups),
    }


def material_data(material):
    tree = material.node_tree
    if not tree:
        return {"surface": plain(material.diffuse_color)}
    nodes = [{
        "name": n.name, "type": n.bl_idname, "image": plain(getattr(n, "image", None)),
        "group": plain(getattr(n, "node_tree", None)), "operation": getattr(n, "operation", None),
        "mute": n.mute, "inputs": [[i.identifier, plain(i.default_value)] for i in n.inputs if hasattr(i, "default_value")],
    } for n in tree.nodes]
    return {"surface": plain(material.diffuse_color), "graph": digest([nodes, [
        [l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier] for l in tree.links
    ]]), "images": sorted({n["image"][1] for n in nodes if n["image"]})}


def inspect():
    scene = bpy.context.scene
    arm = next(o for o in scene.objects if o.type == "ARMATURE")
    ch = {o.name: o for o in scene.objects if o.type == "MESH" and not o.name.startswith("BP8 ")}
    bones = {b.name: {
        "parent": b.parent.name if b.parent else None, "rest": plain(b.bone.matrix_local),
        "length": b.bone.length, "head": plain(b.bone.head_local), "tail": plain(b.bone.tail_local),
        "deform": b.bone.use_deform, "constraints": constraints(b.constraints), "rotation_mode": b.rotation_mode,
    } for b in arm.pose.bones}
    return {
        "filename": Path(bpy.data.filepath).name, "blender": bpy.app.version_string,
        "sha256": sha(bpy.data.filepath),
        "armature": arm.name, "rig_animation": animation(arm), "rig_constraints": constraints(arm.constraints),
        "bones": bones, "vrm": vrm(arm),
        "character_transforms": {o.name: {"basis": plain(o.matrix_basis), "parent": plain(o.parent),
                                        "constraints": constraints(o.constraints)}
                                 for o in [arm, *ch.values()]},
        "meshes": {n: mesh(o) for n, o in ch.items()},
        "materials": {m.name: material_data(m) for m in {m for o in ch.values() for m in o.data.materials if m}},
        "images": {im.name: {"size": plain(im.size), "source": im.source, "colorspace": im.colorspace_settings.name,
                             "packed_sha256": [hashlib.sha256(p.packed_file.data).hexdigest() for p in im.packed_files],
                             "path": bpy.path.abspath(im.filepath) if im.filepath else None,
                             "exists": os.path.isfile(bpy.path.abspath(im.filepath)) if im.filepath else False}
                   for im in bpy.data.images if im.source != "VIEWER"},
        "scene": {"timeline": [scene.frame_start, scene.frame_end, scene.render.fps],
                  "saved_frame": scene.frame_current, "markers": [[m.frame, m.name] for m in scene.timeline_markers],
                  "diagnostic": bool(scene.get("bp8_diagnostic")), "other_objects": [o.name for o in scene.objects
                       if o.type != "ARMATURE" and o.name not in ch]},
        "actions": {a.name: action_info(a) for a in bpy.data.actions},
        "external": bpy.utils.blend_paths(absolute=True, packed=False, local=False),
    }


if __name__ == "__main__":
    output = Path(sys.argv[sys.argv.index("--")+1])
    data = inspect()
    output.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print("BP_AUDITED", data["filename"], len(data["bones"]), len(data["actions"]), flush=True)
