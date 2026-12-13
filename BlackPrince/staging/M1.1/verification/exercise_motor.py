"""Run controlled shoulder sweeps, reachable targets and collision/contact trials."""
import json
import sys
import time
from pathlib import Path

import bpy
import numpy as np

STAGE = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0,str(STAGE/"movement_lab"))
from black_prince_movement_lab.generalized import Controller
from black_prince_movement_lab.motor_contract import Command, GripTarget
from black_prince_movement_lab.motion import PAIRS, get_motion
from black_prince_movement_lab.contact import signed_distance

m = get_motion()
m.rig.animation_data.action = None
m.body.data.shape_keys.animation_data.action = None
ctrl = Controller(m)
angle_rows, trials = [], []


def gap(a,b,side):
    return max(float(np.linalg.norm(a[i]-b[j]))*1000 for i,j in PAIRS[side][:3])


def check(name, func):
    start = time.perf_counter()
    result = func()
    result["seconds"] = round(time.perf_counter()-start,3)
    trials.append({"case":name,**result})
    print("M1_1_CASE", name, result["status"], result.get("target_errors_mm"), result.get("contacts"),
          result["seconds"], flush=True)


def sweep():
    for axis in ("abd","flex"):
        for angle in (90,110,130,145,149,153,157,160):
            for sides in ("L","R","LR"):
                values = {s:{"abd":25,axis:angle,"elbow":20,"roll":15} for s in sides}
                ctrl.residual.reset()
                m.apply(values)
                b,c = ctrl.geometry.evaluated()
                before = max(gap(b,c,s) for s in sides)
                offsets = ctrl.residual.evaluate()
                p,_ = ctrl.geometry.evaluated()
                after = max(gap(p,c,s) for s in sides)
                # Every other vertex must remain bitwise unchanged.
                changed = np.flatnonzero(np.max(np.abs(p-b),axis=1)>1e-7)
                assert set(changed)<= {4213,4356,4223,4341,4148,4436,4566,4446,4551,4379}
                assert max(offsets.values())<=12.0001
                angle_rows.append({"axis":axis,"angle":angle,"sides":sides,"before_mm":before,"after_mm":after,
                                   "support":changed.tolist(),"meets_original_8mm_seam_gate":after<=8})
    print("M1_1_SHOULDER_SWEEP",len(angle_rows),round(max(r["before_mm"] for r in angle_rows),3),
          round(max(r["after_mm"] for r in angle_rows),3),flush=True)


def safe(command):
    ctrl.reset_state()
    return ctrl.execute(command)


def grip(side, shape, radius):
    setting = {"abd":47,"flex":24,"elbow":63}
    ctrl.reset_state()
    station = ctrl.execute(Command(joints={side:setting}))
    assert station["status"] == "REACHED", station
    target = ctrl.auto_target(side,shape,radius)
    result = ctrl.execute(Command(joints={side:setting},grips={side:target}))
    result["object"] = {"shape":shape,"radius_m":radius,"center_m":target.center,"axis":target.axis}
    return result


def exercise():
    for side in ("L","R"):
        posture = {"abd":61,"flex":22,"horiz":17,"elbow":52}
        m.apply({side:posture})
        reachable = tuple(ctrl.wrist(side))
        check(side+" feasible wrist target", lambda: safe(Command(wrist_targets={side:reachable})))
        check(side+" impossible wrist target", lambda: safe(Command(wrist_targets={side:(0,-3,1.4)})))
        for shape in ("cylinder","sphere"):
            for radius in (.022,.035):
                check(f"{side} {shape} {radius}", lambda: grip(side,shape,radius))
        for digit in ("index","middle","ring","little"):
            check(f"{side} thumb contact {digit}", lambda: safe(Command(
                    joints={side:{"abd":50,"flex":20,"elbow":70}},pinches={side:digit})))
    check("left reach hips/skirt",lambda:safe(Command(joints={"L":{"abd":8,"flex":-17,"elbow":11,"horiz":33}})))
    check("right reach behind hips",lambda:safe(Command(joints={"R":{"abd":13,"flex":-35,"elbow":65,"horiz":35}})))
    check("crossed arms collision sweep",lambda:safe(Command(
          joints={s:{"abd":24,"flex":70,"horiz":64,"elbow":72} for s in ("L","R")})))
    check("both palms contact",lambda:safe(Command(
          joints={s:{"abd":36,"flex":49,"horiz":46,"elbow":63,"wrist":9} for s in ("L","R")},bilateral_contact="palms")))
    check("bilateral fingertips contact",lambda:safe(Command(
          joints={s:{"abd":39,"flex":48,"horiz":44,"elbow":72,"wrist":14} for s in ("L","R")},bilateral_contact="index")))
    check("asymmetric shoulder elevation",lambda:safe(Command(
          joints={"L":{"abd":159,"elbow":10,"roll":-9},"R":{"flex":87,"elbow":62}})))
    check("neutral reset",lambda:safe(Command()))


def contract_assertions():
    assert signed_distance([[.025,0,0]], GripTarget("sphere",(0,0,0),.025))[0] == 0
    assert abs(signed_distance([[0,0,.08]], GripTarget("cylinder",(0,0,0),.025,half_length=.05))[0]-.03)<1e-9
    for f in (lambda:GripTarget("sphere",(0,float("nan"),0),.024),lambda:Command(wrist_targets={"X":[1,2,3]}),
              lambda:GripTarget("cylinder",(0,0,0),.10), lambda:Command(pinches={"L":"thumb"})):
        try:
            f()
        except ValueError:
            continue
        raise AssertionError("Invalid request accepted")


contract_assertions()
sweep()
exercise()
(STAGE/"verification"/"motor_trials.json").write_text(json.dumps({
    "shoulder": angle_rows,"trials":trials,"portable_validation_checks":6},indent=2),encoding="utf-8")
print("M1_1_TRIALS_RECORDED",len(trials),flush=True)
