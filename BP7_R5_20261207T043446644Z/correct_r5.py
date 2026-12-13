"""Apply the BP7 R5 clap pitch and elbow-only restoration in Blender 5.3."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Quaternion, Vector

R4, ORIGINAL, OUTPUT = map(Path, sys.argv[sys.argv.index("--")+1:][:3])
OUTPUT = OUTPUT.resolve()
FORWARD = float(sys.argv[sys.argv.index("--")+4]) if len(sys.argv[sys.argv.index("--")+1:])==4 else 0.
if not 0. <= FORWARD <= .055:
    raise ValueError("The local clearance refinement must be at most 55 mm")
EXPECTED_ORIGINAL = "43cd75a3188235e2fdf422308cd66193eb879e5d3392cc1266b0484846790201"
EXPECTED_R4 = "1f1b7b51aa6847caae343acb8dc036c088076d03e5ade4a0f12d27b66d861949"
SIDES = ("L", "R")
CORRECTIVE = "BP7_joint_corrective_"
GESTURE = (217, 229, 241, 253)
START, PRAYER = 199, 265
CLAP_Z = 1.305


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def at(frame):
    bpy.context.scene.frame_set(frame)
    bpy.context.view_layer.update()


def vertices(obj):
    data = np.empty(len(obj.data.vertices)*3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", data)
    return data.reshape(-1, 3)


def block_values(block):
    values = np.empty(len(block.data)*3, dtype=np.float32)
    block.data.foreach_get("co", values)
    return values.reshape(-1, 3)


def weights(body):
    names = {g.index: g.name for g in body.vertex_groups}
    return [{names[g.group]: g.weight for g in vert.groups} for vert in body.data.vertices]


def smooth(t):
    return t*t*(3.-2.*t)


def original_bind():
    bpy.ops.wm.open_mainfile(filepath=str(ORIGINAL), use_scripts=False)
    body = bpy.data.objects["body"]
    rig = bpy.data.objects["Armature"]
    return {"vertices": vertices(body), "weights": weights(body),
            "groups": {b.name for b in rig.data.bones if b.use_deform}}


def restore_elbow_vertices(original, body, rig):
    # The two structural supports in R4 do not overlap. Its shoulder edits end
    # within 75 mm of the shoulder and the elbow edits lie in this bind tube.
    # Use exact original weights only where R4 differs inside that tube.
    base = vertices(body)
    if not np.array_equal(base, original["vertices"]):
        raise ValueError("R4 vertex order or rest positions differ from the original")
    to_rig = np.array(rig.matrix_world.inverted() @ body.matrix_world)
    xyz = base @ to_rig[:3,:3].T + to_rig[:3,3]
    domains = {}
    for side in SIDES:
        elbow = rig.data.bones[f"arm_Lower_{side}"]
        origin = np.asarray(elbow.head_local)
        axis = np.asarray(elbow.tail_local) - origin
        axis /= np.linalg.norm(axis)
        off = xyz-origin
        extent = off @ axis
        radial = np.linalg.norm(off-extent[:,None]*axis, axis=1)
        zones = (np.abs(extent)<.0660005) & (radial<.0650005)
        shoulder = np.asarray(rig.data.bones[f"arm_Upper_{side}"].head_local)
        if np.any(np.linalg.norm(xyz[zones]-shoulder,axis=1)<.11):
            raise ValueError("Elbow and shoulder edit supports overlap")
        domains[side] = zones
    domain = domains["L"] | domains["R"]
    current = weights(body)
    changed = []
    for index in np.flatnonzero(domain):
        before, after = original["weights"][int(index)], current[int(index)]
        differing = [name for name in before.keys() | after.keys()
                     if abs(before.get(name,0.)-after.get(name,0.))>1e-7]
        if not differing:
            continue
        if any(name not in original["groups"] for name in differing):
            raise ValueError(f"An unrelated vertex group changed at elbow vertex {index}")
        for name in differing:
            group = body.vertex_groups.get(name)
            old = before.get(name,0.)
            if group is None:
                raise ValueError(f"Original deform group is absent in R4: {name}")
            if old:
                group.add([int(index)],old,"REPLACE")
            else:
                group.remove([int(index)])
        changed.append(int(index))

    basis = block_values(body.data.shape_keys.reference_key)
    changed_per_key = {}
    for block in body.data.shape_keys.key_blocks:
        if not block.name.startswith(CORRECTIVE):
            continue
        coords = block_values(block)
        ids = np.flatnonzero(domain & np.any(coords!=basis,axis=1))
        if not len(ids):
            continue
        coords[ids] = basis[ids]
        block.data.foreach_set("co",coords.ravel())
        changed_per_key[block.name] = int(len(ids))
    body.data.update()
    return {"weights_restored":len(changed), "changed_ids":changed,
            "bind_elbow_ids":np.flatnonzero(domain).tolist(),
            "corrective_keys_changed":changed_per_key}


def pad_center(body, pad_ids):
    evaluated = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    points = vertices(evaluated)
    return body.matrix_world @ Vector(points[pad_ids].mean(axis=0))


def set_arm_rotation(arm, q):
    # Matrix assignment solves the local quaternion in the existing clavicle
    # frame. Restore location and scale so the shoulder pivot cannot migrate.
    loc, scale = arm.location.copy(), arm.scale.copy()
    frame = q.to_matrix().to_4x4()
    frame.translation = arm.head
    arm.matrix = frame
    arm.location, arm.scale = loc, scale


def fixed_elbow(shoulder, wrist, pole, upper_length, forearm_length):
    """Intersect the two bone-length spheres on the original elbow side."""
    reach = wrist-shoulder
    direction = reach.normalized()
    projected = (upper_length**2 - forearm_length**2 + reach.length_squared)/(2*reach.length)
    height = math.sqrt(upper_length**2 - projected**2)
    elbow_plane = pole-shoulder
    elbow_plane -= elbow_plane.dot(direction)*direction
    return shoulder+projected*direction+height*elbow_plane.normalized()


def set_clap_pitch(body,rig,pad_ids):
    at(229)
    arms = [rig.pose.bones[f"arm_Upper_{side}"] for side in SIDES]
    pivots = [arm.head.copy() for arm in arms]
    arm_axis = (pivots[0]-pivots[1]).normalized()
    if arm_axis.x<.9999:
        raise ValueError("Shoulder pivots do not form a shared lateral axis")
    pivot = (pivots[0]+pivots[1])*.5
    world_peak = pad_center(body,pad_ids)
    peak = rig.matrix_world.inverted() @ world_peak
    low, high = 0., math.radians(45.)
    for _ in range(30):
        mid = (low+high)*.5
        rotated = pivot + Quaternion(arm_axis,mid) @ (peak-pivot)
        if rotated.z>CLAP_Z:
            low = mid
        else:
            high = mid
    angle = (low+high)*.5
    forward_vector = Vector((0,-FORWARD,0))
    elbow_correction={}
    if FORWARD:
        rigid = Quaternion(arm_axis,angle)
        for side,arm in zip(SIDES,arms):
            lower=rig.pose.bones[f"arm_Lower_{side}"]
            wrist=rig.pose.bones[f"hand_{side}"]
            shoulder=arm.head.copy()
            elbow=shoulder+rigid@(lower.head-shoulder)
            contact=shoulder+rigid@(wrist.head-shoulder)+forward_vector
            refined=fixed_elbow(shoulder,contact,elbow,arm.length,lower.length)
            elbow_correction[side]=(elbow-shoulder).rotation_difference(refined-shoulder)
    for frame in range(START+1,PRAYER):
        at(frame)
        if frame<217:
            amount=smooth((frame-START)/(217-START))
        elif frame<=253:
            amount=1.
        else:
            amount=smooth((PRAYER-frame)/(PRAYER-253))
        rotate = Quaternion(arm_axis,angle*amount)
        for side,arm in zip(SIDES,arms):
            lower=rig.pose.bones[f"arm_Lower_{side}"]
            hand=rig.pose.bones[f"hand_{side}"]
            keyed=(arm,lower,hand) if FORWARD else (arm,)
            reference={b.name:b.rotation_quaternion.copy() for b in keyed}
            upper_world=rotate @ arm.matrix.to_quaternion()
            if FORWARD:
                shoulder=arm.head.copy()
                wrist=shoulder+rotate@(hand.head-shoulder)+amount*forward_vector
                lower_world=rotate@lower.matrix.to_quaternion()
                hand_world=rotate@hand.matrix.to_quaternion()
                correction=Quaternion().slerp(elbow_correction[side],amount)
                upper_world=correction@upper_world
            set_arm_rotation(arm,upper_world)
            if FORWARD:
                bpy.context.view_layer.update()
                desired=wrist-lower.head
                # Preserve lateral approach and bone length. The open positions
                # follow the same fixed-elbow arc through the translated contact.
                total=lower.length
                sagittal=Vector((0,desired.y,desired.z)).normalized()
                radius=math.sqrt(max(0.,total**2-desired.x**2))
                target=Vector((desired.x,0,0))+radius*sagittal
                transform=(lower_world@Vector((0,1,0))).rotation_difference(target)
                set_arm_rotation(lower,transform@lower_world)
                bpy.context.view_layer.update()
                set_arm_rotation(hand,hand_world)
            for b in keyed:
                if b.rotation_quaternion.dot(reference[b.name])<0:
                    b.rotation_quaternion.negate()
                b.keyframe_insert(data_path="rotation_quaternion",frame=frame,group=b.name)
    return {"target_contact_z_m":CLAP_Z,"measured_r4_center_m":list(world_peak),
            "pitch_deg":math.degrees(angle),"shared_axis_armature":list(arm_axis),
            "clearance_nudge_mm":FORWARD*1000,
            "pivot_center_armature":list(pivot), "modified_frames":[START+1,PRAYER-1],
            "clap_key_frames":list(GESTURE),"prayer_frame_unchanged":PRAYER}


def main():
    if not OUTPUT.is_dir() or digest(R4)!=EXPECTED_R4 or digest(ORIGINAL)!=EXPECTED_ORIGINAL:
        raise ValueError("Input file hash or output directory does not match this correction")
    dest=OUTPUT/"BlackPrince_BP7_r5.blend"
    if dest.exists():
        raise FileExistsError(dest)
    original=original_bind()
    bpy.ops.wm.open_mainfile(filepath=str(R4),use_scripts=False)
    at(1)
    body=bpy.data.objects["body"]
    rig=bpy.data.objects["Armature"]
    bpy.context.preferences.filepaths.save_version=0
    elbow=restore_elbow_vertices(original,body,rig)
    build=json.loads((R4.parent/"build_r4.json").read_text(encoding="utf-8"))["clap"]["pad_vertices"]
    pad_ids=sorted(set(build["L"]+build["R"]))
    clap=set_clap_pitch(body,rig,pad_ids)
    at(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(dest),compress=True)
    report={"original_sha256":digest(ORIGINAL),"r4_sha256":digest(R4),"r5_sha256":digest(dest),
            "clap":clap,"elbow":elbow,"clap_pad_ids":build}
    (OUTPUT/"build.json").write_text(json.dumps(report,indent=2))
    print("R5_SAVED",dest,clap,"restored vertices",elbow["weights_restored"],flush=True)


if __name__=="__main__":
    main()

