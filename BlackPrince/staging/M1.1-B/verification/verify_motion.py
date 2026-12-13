"""Measure independently evaluated distal motion, preserve upstream rig, classify BP8 evidence."""
import collections
import json
import random
import sys
import time
from pathlib import Path

import bpy
import numpy as np

s=Path(__file__).resolve().parents[1]
project=s.parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(s/"movement_lab"))
from black_prince_movement_lab.distal import DistalController
from black_prince_movement_lab.distal_cases import CASES,sweep
from black_prince_movement_lab.distal_contract import LIMITS,NEUTRAL
from black_prince_movement_lab.distal_lab import STANCE
from black_prince_movement_lab.motion import get_motion,readco
from black_prince_movement_lab.motor_contract import Command

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
m.apply(STANCE)
actor=DistalController(m)
protected=[b for b in m.rig.pose.bones if not b.name.startswith(
    ("arm_Lower_","arm_LowerS_","hand_","thumb","index","middle","ring","little"))]
matrix=np.asarray([list(row) for b in protected for row in b.matrix],dtype=np.float32)
support=np.unique(np.concatenate([v.ids for v in actor.surfaces.values()]))
outside=np.ones(len(actor.basis),dtype=bool)
outside[support]=False
m.body.data.calc_loop_triangles()
tris=np.asarray([t.vertices[:] for t in m.body.data.loop_triangles])


def positions(obj):
    return readco(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)


def areas(p):
    q=p[tris]
    return np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1)*.5


bind=areas(actor.basis)
masks={}
for side,arm in actor.limbs.items():
    pivot=np.asarray(arm.lower.bone.head_local)
    lateral=(actor.basis-pivot)@np.asarray(arm.axis)
    for zone,point,dist in (("elbow",arm.lower.bone.head_local,.065),
                            ("forearm",arm.lower.bone.head_local.lerp(arm.hand.bone.head_local,.53),.067),
                            ("wrist",arm.hand.bone.head_local,.045)):
        near=np.linalg.norm(actor.basis-np.asarray(point),axis=1)<dist
        masks[side,zone]=near[tris].all(axis=1)&(bind>1e-8)
cloth=positions(m.cloth)

MEASURE=("elbow_measured_deg","pronation_measured_deg","wrist_flex_measured_deg","wrist_dev_measured_deg")


def measure(cmd):
    start=time.perf_counter()
    result=actor.execute(cmd)
    pose_ms=(time.perf_counter()-start)*1000
    errors=[abs(data[field]-data["joint_values_deg"][name]) for data in result["sides"].values()
            for field,name in zip(MEASURE,LIMITS)]
    largest=max(errors,default=0.)
    assert largest<.15,(cmd,result,largest)
    x=positions(m.body)
    assert np.isfinite(x).all()
    assert np.array_equal(matrix,np.asarray([list(row) for b in protected for row in b.matrix],dtype=np.float32))
    assert np.array_equal(positions(m.cloth),cloth)
    for side,arm in actor.limbs.items():
        assert abs((arm.hand.head-arm.lower.head).length-arm.length)<5e-6
    actor.key.value=0.
    bpy.context.view_layer.update()
    plain=positions(m.body)
    assert np.array_equal(x[outside],plain[outside])
    actor.key.value=1.
    areas_x=areas(x)
    areas_raw=areas(plain)
    values={}
    for (side,region),mask in masks.items():
        measured=areas_x[mask]/bind[mask]
        prior=areas_raw[mask]/bind[mask]
        values[f"{side}:{region}"]={
            "compressed_before":int((prior<.32).sum()),"compressed_after":int((measured<.32).sum()),
            "before_p05":float(np.quantile(prior,.05)),"after_p05":float(np.quantile(measured,.05)),
            "min_ratio":float(measured.min())}
    return x,result,largest,values,pose_ms


case_results={}
verification=s/"verification"
with (verification/"continuous_motion_samples.jsonl").open("w",encoding="utf-8") as f:
    for key,_label,region in CASES:
        if key=="manual":
            continue
        for side in ("L","R","B"):
            prev=None
            samples=81
            strain=collections.defaultdict(lambda:[0,0,0])
            max_change=0.
            max_sensor=0.
            pose_time=[]
            for n in range(samples):
                req=sweep(key,side,n/(samples-1))
                x,result,err,metrics,p_ms=measure(Command(joints=req))
                change=0. if prev is None else float(np.linalg.norm(x[support]-prev[support],axis=1).max()*1000)
                prev=x
                max_change=max(change,max_change)
                max_sensor=max(err,max_sensor)
                pose_time.append(p_ms)
                for label,data in metrics.items():
                    t=strain[label]
                    t[0]=max(t[0],data["compressed_before"])
                    t[1]=max(t[1],data["compressed_after"])
                    t[2]=max(t[2],data["compressed_after"]-data["compressed_before"])
                f.write(json.dumps({"scenario":key,"side":side,"sample":n,"status":result["status"],
                                    "joint_commands":req,"observed":result["sides"],"largest_angle_error_deg":err,
                                    "pose_step_mm":change,"strain":metrics})+"\n")
            concerned=[f"{S}:{region if region!='shaft' else 'forearm'}" for S in ("L","R") if side in (S,"B")]
            geometry="REVIEW" if any(strain[k][1]>=5 for k in concerned) else "SCREEN_PASS"
            case_results[f"{key}:{side}"]={"samples":samples,"max_angle_error_deg":max_sensor,
                "largest_adjacent_step_mm":max_change,"controller_median_ms":float(np.median(pose_time)),
                "geometry_screen":geometry,"regional_strain_worst_counts":dict(strain),
                " strain_fields":["raw max","corrected max","largest increase at same sample"]}
        print("M1B_SWEEPS",key,flush=True)

rng=random.Random(742106)
novel=[]
for i in range(32):
    cmd=Command(joints={side:{"elbow":rng.uniform(26,118),"twist":rng.uniform(-58,59),
                             "wrist":rng.uniform(-41,47),"dev":rng.uniform(-13,19)} for side in ("L","R")})
    _,r,e,ss,_=measure(cmd)
    novel.append({"sample":i,"status":r["status"],"max_angle_error_deg":e,"metric":ss})
assert all(x["status"]=="REACHED" for x in novel)

targets={}
for side in ("L","R"):
    options={side:{"elbow":81.,"twist":32.,"wrist":-18.,"dev":-9.}}
    target=actor.execute(Command(joints=options))["sides"][side]["wrist_m"]
    result=actor.execute(Command(joints=options,wrist_targets={side:target}))
    assert result["status"]=="REACHED" and result["target_errors_mm"][side]<1e-2
    unreachable=actor.execute(Command(wrist_targets={side:(0.,-3.,1.5)}))
    assert unreachable["status"]=="UNREACHABLE" and unreachable["target_errors_mm"][side]>12
    targets[side]={"reachable":result["target_errors_mm"][side],"unreachable":unreachable["target_errors_mm"][side]}
assert actor.execute(Command(joints={"L":{"wrist":68.,"dev":32.}}))["status"]=="LIMITED"
assert actor.execute(Command(joints={"R":{"elbow":-5.}}))["status"]=="LIMITED"
try:
    actor.execute(Command(joints={"L":{"elbow":float("nan")}}))
except ValueError:
    pass
else:
    raise AssertionError("Nonfinite input accepted")

history=project/"verification"/"historical"/"BP8"
old=json.loads((history/"automated_qualification.json").read_text(encoding="utf-8"))["cases"]
historic={row["id"]:row for row in old}
catalog=json.loads((s/"movement_lab"/"clips.json").read_text(encoding="utf-8"))["catalog"]
bp8=[]
for c in catalog:
    if c["category"] not in ("forearms","wrists"):
        continue
    values={s:{k:v for k,v in row.items() if k in LIMITS} for s,row in c["waypoints"][-1].items()}
    _,r,e,ss,_=measure(Command(joints=values))
    original=historic[c["id"]]
    bp8.append({"id":c["id"],"historical_verdict":original["verdict"],
                "historical_witness":original["witness_joint"],"historical_reason":original["reason"],
                "historical_peak_frame":c["peak"],"distal_measurement":ss,
                "test":"Distal waypoint only, BP8 saved all-channel replay verified separately",
                "status":r["status"],"angle_error_deg":e})
assert len(bp8)==44,len(bp8)
deferred=[{"id":x["id"],"historical":x["verdict"],"reason":x["reason"],"witness":x["witness_joint"]}
          for x in old if x["id"].startswith("shoulders.") or "armhole" in x["reason"].lower()]
(verification/"bp8_distal_screen.json").write_text(json.dumps({"distal_only":bp8,"deferred_or_out_of_scope_shoulder_cases":deferred,
 "historical_totals":dict(collections.Counter(x["verdict"] for x in old)),
 "historical_source":"BlackPrince/verification/historical/BP8/automated_qualification.json"},indent=2),encoding="utf-8")
result={"status":"AUTOMATED MOTION CHECKS EXECUTED","cases":case_results,
        "continuous_pose_count":sum(r["samples"] for r in case_results.values()),"novel_seed":742106,"novel":novel,
        "wrist_targets":targets,"bp8_distal_cases":len(bp8),"peak_angle_error_deg":max(r["max_angle_error_deg"] for r in case_results.values()),
        "shoulder_and_wardrobe":"Exact during every distal sample",
        "geometry_counts_diagnostic":"M1.1-B diagnostic triangle screen: REVIEW at five or more faces under 32% of bind area. The historical BP8 verdict remains separate."}
(verification/"motion_verification.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
manual=verification/"owner"/"distal_manual.json"
if not manual.exists():
    manual.write_text(json.dumps({"origin":"Owner review pending","results":{
        f"{key}:{side}":{"verdict":"NOT TESTED"} for key,_,_ in CASES for side in ("L","R","B")}},indent=2),encoding="utf-8")
print("M1B_MOTION_COMPLETE",result["continuous_pose_count"],result["peak_angle_error_deg"],
      collections.Counter(v["geometry_screen"] for v in case_results.values()),len(bp8),flush=True)
