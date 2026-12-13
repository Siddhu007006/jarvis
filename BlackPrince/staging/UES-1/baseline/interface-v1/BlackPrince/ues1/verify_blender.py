"""Independently compare authored playback and generated continuous UES-1 poses."""
from pathlib import Path
from tempfile import TemporaryDirectory
from math import radians
from time import perf_counter_ns
import sys

import bpy
from mathutils import Quaternion

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"verification")]
import verify_foundation as approved

from BlackPrince.ues import publication as foundation
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import FrameGoal, JointGoal
from BlackPrince.ues.verify_blender import compare, detached, summarize
from BlackPrince.ues1.kinematics import Plane, Probe, Target, rotation
from BlackPrince.ues1.motion import ContinuousMotor, Move
from BlackPrince.ues1.publication import STAGE, recipe


def proof(rig):
    motor = ContinuousMotor(load_anatomy())
    kin = motor.kinematics
    target = "joint.left_hand"
    left = "joint.left_upper_arm"
    foot = "joint.right_foot"
    leg = "joint.right_upper_leg"
    head = "joint.head"
    point = (0.,.075,0.)
    bind = motor.state.pose.transforms
    n = 0
    maxp = maxr = 0.
    timings = []
    cases = []
    for i,values in enumerate(((1.2,-2.4),(-2.8,1.9),(3.,2.1),(-1.7,-3.))):
        desired = kin.bind()
        desired[kin.indices[left],0] = radians(values[0])
        desired[kin.indices[leg],2] = radians(values[1])
        poses = kin.forward(desired)
        plane = Plane(Probe(target,point),(0.,0.,1.),bind[target].point(point)[2]-.07)
        goals = (Target(FrameGoal(target,poses[target].point(point),poses[target].orientation_xyzw,point),(left,target)),
                 Target(FrameGoal(foot,orientation_xyzw=poses[foot].orientation_xyzw),(leg,foot)),
                 Target(JointGoal(head,rotation((0.,radians(i-1.5),0.)))))
        result = motor.submit("verifier",Move(str(i),goals,speed=.5+i*.22,constraints=(plane,)))
        assert result.status=="accepted",result
        while motor.active:
            start = perf_counter_ns()
            result = motor.tick(.033)
            for key in kin.actuators:
                x,y,z,w = motor.state.joints[key].orientation_xyzw
                rig.pose.bones[kin.anatomy.segments[key].bone].rotation_quaternion = Quaternion((w,x,y,z))
            bpy.context.view_layer.update()
            timings.append((perf_counter_ns()-start)/1e6)
            p,r = compare(rig,motor.state)
            maxp,maxr = max(maxp,p),max(maxr,r)
            n += 1
            assert n<250
        assert result.status=="reached" and all(r.reached for r in result.residuals),result
        cases.append(result.to_wire())
    assert maxp<2e-5 and maxr<2e-5,(maxp,maxr)
    return {"status":"PASS","cases":cases,"frames":n,"checked_bones_per_frame":len(kin.anatomy.segments),
            "maximum_position_error_m":maxp,"maximum_orientation_coefficient_error":maxr,
            "tick_and_blender_update":summarize(timings)}


def main():
    source = recipe()
    assets = source["foundation"]["assets"]
    approved.open_blend(foundation.SOURCES[foundation.MASTER])
    channels = approved.approved_binding()
    baseline = approved.evaluated_hashes()
    assert len(baseline)==337 and not channels["rig"] and not channels["shape_keys"]
    with TemporaryDirectory(prefix="blackprince-ues1-regression-") as scratch:
        copy = foundation.prepare(scratch,source["foundation"])
        approved.open_blend(Path(scratch)/foundation.MASTER)
        approved.approved_binding()
        assert approved.evaluated_hashes()==baseline
        approved.open_blend(copy)
        regression = approved.verify_bp8()
        approved.approved_binding()
        assert approved.evaluated_hashes()==baseline
        generated = proof(detached(bpy.context.scene))
    assert source==recipe()
    evidence = {"comparison_status":"PASS","r6_frames_exact":len(baseline),"r6_independent_assets":2,
        "bp8":regression,"assets":assets,"blender":bpy.app.version_string,"ues1_source":source,
        "continuous_native_pose":generated,"inherited_warnings":channels}
    foundation.atomic_json(STAGE/"verification/blender_regression.json",evidence)
    print("UES1_REGRESSION",len(baseline),regression["clips"],generated["frames"],generated["maximum_position_error_m"])


if __name__=="__main__":
    main()
