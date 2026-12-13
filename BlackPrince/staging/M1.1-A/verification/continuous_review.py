"""Exercise the released shoulder controller over whole up/down and axial paths."""
import collections
import json
import math
import sys
import time
from pathlib import Path

import bpy
import numpy as np

root=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(root/"movement_lab"))
from black_prince_movement_lab.motion import PAIRS,get_motion,readco
from black_prince_movement_lab.structural_shoulder import MAX_ELEVATION,Structure,drive
from black_prince_movement_lab.shoulder_lab import CASES,sweep_controls

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
a=Structure(m)
m.body.data.calc_loop_triangles()
tris=np.array([p.vertices[:] for p in m.body.data.loop_triangles])
vertex_masks={s:np.linalg.norm(a.basis-a.patches[s].socket,axis=1)<.086 for s in "LR"}
def areas(x):
    p=x[tris]
    return np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1)*.5
original=areas(a.basis)
masks={s:vertex_masks[s][tris].all(axis=1)&(original>1e-8) for s in "LR"}
support=np.unique(np.concatenate([p.original for p in a.patches.values()]))
outside=np.ones(len(a.basis),dtype=bool)
outside[support]=False


def deform():
    g=bpy.context.evaluated_depsgraph_get()
    b=readco(m.body.evaluated_get(g).data.vertices)
    c=readco(m.cloth.evaluated_get(g).data.vertices)
    return b,c


def metric(x,cloth,side):
    mask=masks[side]
    r=areas(x)[mask]/original[mask]
    seam=max(float(np.linalg.norm(x[i]-cloth[j]))*1000 for i,j in PAIRS[side][:3])
    return {"under_32":int((r<.32).sum()),"p05":round(float(np.quantile(r,.05)),6),
            "area_min":round(float(r.min()),6),"area_max":round(float(r.max()),6),"rim_max_mm":round(seam,5)}


def inspect(request,previous):
    started=time.perf_counter()
    result=drive(m,a,request,weld=False)
    x,c=deform()
    q=np.array([list(m.bones["arm_Upper_"+s].rotation_quaternion) for s in "LR"])
    assert len(x)==len(a.basis) and np.isfinite(x).all()
    assert all(abs(result[s]["elevation_deg"]-request[s][0])<.10 for s in "LR")
    assert max(v["maximum_bind_offset_mm"] for v in result.values())<=40.001
    dt=(time.perf_counter()-started)*1000
    delta=0.
    step=0.
    if previous is not None:
        delta=float(np.linalg.norm(x[support]-previous[0][support],axis=1).max()*1000)
        step=math.degrees(2*math.acos(float(np.clip(np.abs(np.sum(q*previous[1],axis=1)).min(),-1,1))))
    for s in "LR":
        if request[s][0]<=91.99:
            assert result[s]["strength"]==0.
        if request[s][0]<=75.99:
            assert result[s]["maximum_bind_offset_mm"]==0.
    after={s:metric(x,c,s) for s in "LR"}
    a.disable()
    bpy.context.view_layer.update()
    base,oldc=deform()
    assert np.array_equal(x[outside],base[outside]) and np.array_equal(c,oldc)
    before={s:metric(base,c,s) for s in "LR"}
    return (x,q), {"request":request,"applied":result,"after":after,"before":before,
                    "max_step_mm":round(delta,5),"joint_step_deg":round(step,5),"pose_ms":round(dt,5)}


def summary(rows):
    return {"samples":len(rows),"larger_deformation_steps":sum(r["max_step_mm"]>10 for r in rows),
            "max_pose_step_mm":max(r["max_step_mm"] for r in rows),
            "max_joint_step_deg":max(r["joint_step_deg"] for r in rows),
            "pose_median_ms":round(float(np.median([r["pose_ms"] for r in rows])),3),
            "worst_side":{s:{"raw_p05":min(r["before"][s]["p05"] for r in rows),
                             "corrected_p05":min(r["after"][s]["p05"] for r in rows),
                             "raw_acute_faces":max(r["before"][s]["under_32"] for r in rows),
                             "corrected_acute_faces":max(r["after"][s]["under_32"] for r in rows),
                             "raw_largest_area_factor":max(r["before"][s]["area_max"] for r in rows),
                             "corrected_largest_area_factor":max(r["after"][s]["area_max"] for r in rows),
                             "rim_max_mm":max(r["after"][s]["rim_max_mm"] for r in rows)} for s in "LR"}}


vf=root/"verification"
subsets={}
with (vf/"shoulder_release_samples.jsonl").open("w",encoding="utf-8") as stream:
    for case,_,_ in CASES:
        if case=="manual":
            continue
        m.apply({s:{"elbow":14} for s in "LR"})
        previous=None
        steps=176*2-1 if case not in {"asymmetric","rotation"} else 177
        rows=[]
        for i in range(steps):
            sample=sweep_controls(case,i/(steps-1))
            previous, data=inspect(sample,previous)
            rows.append(data)
            stream.write(json.dumps({"case":case,"sample":i,**data})+"\n")
        subsets[case]=summary(rows)
        print("M1A_CONTINUOUS",case,subsets[case],flush=True)

m.apply({s:{"elbow":14} for s in "LR"})
drive(m,a,{"L":(160.,35.,15.),"R":(150.,62.,-12.)},weld=False)
b,c=deform()
a.weld.show_viewport=True
bpy.context.view_layer.update()
b1,c1=deform()
assert len(b)-len(b1)<=68 and len(b)>len(b1) and np.array_equal(c,c1)
author=vf/"owner"/"shoulder_manual.json"
if not author.exists():
    author.write_text(json.dumps({"origin":"Owner shoulder review","results":{
        case:{"verdict":"NOT TESTED"} for case,_,_ in CASES}},indent=2),encoding="utf-8")
(vf/"shoulder_release_checks.json").write_text(json.dumps({
    "cases":subsets,"samples":sum(q["samples"] for q in subsets.values()),
    "angles": [0,30,60,90,120,135,150,160,170,int(MAX_ELEVATION)],
    "solve_envelope_deg":[0,MAX_ELEVATION],"max_command_error_deg":.1,
    "mesh_outside_patch":"exact at every tested step",
    "weld_reduced_vertex_count":len(b)-len(b1),"retained_rest_geometry":True,
    "status":"AUTOMATED_MOTION_CHECKS_EXECUTED; OWNER_REVIEW_PENDING",
    "area_metric":"Faces whose area is below 32% of bind are reported, with no relaxed qualification threshold."
},indent=2),encoding="utf-8")
print("M1A_CONTINUOUS_COMPLETE",sum(q["samples"] for q in subsets.values()),flush=True)
