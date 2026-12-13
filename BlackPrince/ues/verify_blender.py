"""Independently reopen pinned inputs and test UES-0 against real Blender transforms."""
from math import cos, radians, sin
from pathlib import Path
from random import Random
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import addon_utils
import bpy
from mathutils import Matrix, Quaternion, Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"verification")]
import verify_foundation as approved
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import Command, FrameGoal, JointGoal, Motor, Status
from BlackPrince.ues.publication import LAB, MASTER, SOURCES, STAGE, atomic_json, prepare, recipe

MODEL = load_anatomy()


def angle(axis,d):
    h = radians(d)*.5
    return (*(sin(h) if i==axis else 0. for i in range(3)),cos(h))


def detached(scene):
    for x in scene.objects:
        if x.animation_data:
            x.animation_data.action = None
        if x.type=="MESH" and x.data.shape_keys and x.data.shape_keys.animation_data:
            x.data.shape_keys.animation_data.action = None
    rig = bpy.data.objects["Armature"]
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    return rig


def compare(rig,state):
    delta_pos = 0.
    delta_matrix = 0.
    for name,segment in MODEL.segments.items():
        expected = state.pose.transforms[name]
        x,y,z,w = expected.orientation_xyzw
        actual = rig.pose.bones[segment.bone].matrix
        delta_pos = max(delta_pos,(actual.translation-Vector(expected.position_m)).length)
        reference = Quaternion((w,x,y,z)).to_matrix()
        delta_matrix = max(delta_matrix,max(abs(reference[i][j]-actual[i][j]) for i in range(3) for j in range(3)))
    return delta_pos,delta_matrix


def summarize(values):
    return {"samples":len(values),"median_ms":median(values),"p95_ms":sorted(values)[int(.95*len(values))-1],
            "max_ms":max(values)}


def proof(rig):
    rng = Random(372026)
    motor = Motor(MODEL)
    pos,rot = compare(rig,motor.state)
    timing = []
    accepted = 0
    for i in range(40):
        motor.reset()
        active = (("joint.head","joint.left_upper_arm","joint.right_foot"),
                  ("joint.spine","joint.right_upper_leg"),
                  ("joint.left_index_proximal","joint.right_foot"),
                  ("joint.left_upper_arm","joint.right_hand","joint.neck"))[i%4]
        delta = {name:angle(rng.randrange(3),rng.uniform(-10.,10.)) for name in active}
        targets = MODEL.fk(delta)
        objectives = []
        for j,(name,q) in enumerate(delta.items()):
            target = targets[name]
            local = (0.,max(.02,MODEL.segments[name].length_m*.52),0.)
            if (i+j)%3==0:
                goals = JointGoal(name,q)
            elif (i+j)%3==1:
                goals = FrameGoal(name,orientation_xyzw=target.orientation_xyzw)
            else:
                goals = FrameGoal(name,target.point(local),target.orientation_xyzw,local)
            objectives.append(goals)
        request = Command(f"generated-{i}",tuple(objectives))
        assert motor.submit("blender",request).status==Status.ACCEPTED
        assert motor.begin("blender",request.command_id).status==Status.EXECUTING
        result = motor.finish("blender",request.command_id)
        assert result.status==Status.REACHED, result
        accepted += 1
        start = perf_counter_ns()
        for name in MODEL.preview:
            x,y,z,w = motor.state.joints[name].orientation_xyzw
            rig.pose.bones[MODEL.segments[name].bone].rotation_quaternion = Quaternion((w,x,y,z))
        bpy.context.view_layer.update()
        timing.append((perf_counter_ns()-start)/1e6)
        a,b = compare(rig,motor.state)
        pos,rot = max(pos,a),max(rot,b)
    assert pos<2e-5 and rot<2e-5,(pos,rot)
    return {"generated_commands":accepted,"bones_per_checkpoint":len(MODEL.segments),
            "bound_and_generated_checkpoints":accepted+1,"max_position_error_m":pos,
            "max_orientation_matrix_coefficient_error":rot,"blender_pose_update":summarize(timing)}


def native_ik():
    rig = detached(bpy.context.scene)
    target = bpy.data.objects.new("UES feasibility IK target",None)
    bpy.context.scene.collection.objects.link(target)
    lower = rig.pose.bones["arm_Lower_L"]
    constraint = lower.constraints.new("IK")
    constraint.target = target
    constraint.chain_count = 2
    constraint.iterations = 64
    times,errors = [],[]
    for i in range(70):
        target.location = (.463+.011*cos(i*.11),-.065+.016*sin(i*.13),1.38+.017*cos(i*.19))
        start = perf_counter_ns()
        bpy.context.view_layer.update()
        dt = (perf_counter_ns()-start)/1e6
        error = (lower.tail-target.location).length
        if i>=10:
            times.append(dt)
            errors.append(error)
    assert max(errors)<.002, max(errors)
    return {**summarize(times),"max_endpoint_error_m":max(errors),
            "scope":"native Blender IK with two bones from Black Prince, in-memory witness only",
            "rigify_found":any("rigify" in a.__name__ for a in addon_utils.modules())}


def main():
    verified_recipe = recipe()
    assets = verified_recipe["assets"]
    approved.open_blend(SOURCES[MASTER])
    channels = approved.approved_binding()
    expected = approved.evaluated_hashes()
    assert len(expected)==337 and not channels["rig"] and not channels["shape_keys"]
    with TemporaryDirectory(prefix="blackprince-ues0-verifier-") as scratch:
        scratch = Path(scratch)
        lab = prepare(scratch,verified_recipe)
        approved.open_blend(scratch/MASTER)
        approved.approved_binding()
        assert approved.evaluated_hashes()==expected
        approved.open_blend(lab)
        bp8 = approved.verify_bp8()
        approved.approved_binding()
        assert approved.evaluated_hashes()==expected
        data = proof(detached(bpy.context.scene))
        ik = native_ik()
    assert recipe()==verified_recipe
    result = {"comparison_status":"PASS","assets":assets,"blender":bpy.app.version_string,
              "r6_frames_exact":len(expected),"r6_independent_candidate_assets":2,
              "files":verified_recipe["files"],"bp8":bp8,"inherited_channel_warnings":channels,"fk":data,"native_ik":ik}
    atomic_json(STAGE/"verification/blender_verification.json",result)
    print("UES0_BLENDER",result,flush=True)


if __name__=="__main__":
    main()

