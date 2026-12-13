"""Exercise dynamic routes and check reopened Blender meshes independently."""
from collections import Counter
from dataclasses import asdict
from itertools import pairwise
import json
from pathlib import Path
import random
from statistics import median
import sys
from time import perf_counter

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE),str(HERE.parent/"movement_lab")]
from black_prince_movement_lab.collision import Collider, section
from black_prince_movement_lab.contact_motion import ARC_BOUND, POSES, preset, SIDES
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.motor_contract import Command
from mesh_screen import Screen, bind_controller

m = get_motion()
c = bind_controller(m)
screen = Screen(m)
claims = {}
rows = []
fks = []
display_times = []
plan_times = []


def check(key, value):
    claims[key] = bool(value)


# An outside-to-outside sweep through a thin obstacle must see the crossing.
block = section("thin cloth","clothing",[(-.005,-.2),(.005,-.2),(.005,.2),(-.005,.2)],-.2,.2)
primitive = Collider([block],[.014],["palm"],skin=0.)
start = np.array([[[-.23,0.,0.]],[[5.,0.,0.]]])
end = np.array([[[.23,0.,0.]],[[5.,0.,0.]]])
hit = primitive.sweep(start,end)
check("thin cloth no endpoint tunnelling", hit and abs(hit.fraction-(.23-.019)/.46)<1e-6
      and not primitive.sweep(start,start) and not primitive.sweep(end,end))
moving = Collider([], [.02],["palm"],skin=0.)
a = np.array([[[-.2,0,0]],[[.2,0,0.]]])
check("relative bilateral crossing", abs(moving.sweep(a,a[::-1]).fraction-.45)<1e-6)
check("distance-separated relative motion",moving.sweep(a,a+1.) is None)
parallel = start.copy()
parallel[0,0,1] = .3
parallel2 = end.copy()
parallel2[0,0,1] = .3
check("parallel near miss",primitive.sweep(parallel,parallel2) is None)


def sample(name, request, sides, expected=None, handle=True, geometry=True):
    result = c.plan(request,contacts=expected,handling=handle)
    plan_times.append(result.runtime_ms)
    n = len(result.poses)
    centers = [c.centers(pose) for pose in result.poses]
    for a,b in pairwise(centers):
        hit = c.collider.sweep(a,b,margin=ARC_BOUND)
        if handle:
            check(name+" / guard segment clear",claims.get(name+" / guard segment clear",True) and hit is None)
    scores = []
    for i,pose in enumerate(result.poses):
        if i==n-1 or geometry and (i%3==0 or i==n-2):
            t = perf_counter()
            c.display(pose)
            display_times.append((perf_counter()-t)*1000)
            scores.append(screen.check())
            for s,p in zip(SIDES,pose):
                live = m.rig.matrix_world@c.arms[s].limb.hand.head
                fks.append(float(np.linalg.norm(np.asarray(live)-c.arms[s].wrist(p))))
    observed = {k:max(x.get(k,0) for x in scores) for k in sorted(set().union(*(v.keys() for v in scores)))}
    rows.append({"case":name,"side":"".join(sides),"handled":handle,"status":result.status,"path":result.policy,
                 "adjusted":result.adjusted,"sample_count":n,"mesh_samples":len(scores),"mesh_peak":observed,
                 "mesh_endpoint":scores[-1],"requested_m":request.wrist_targets,"contacts":result.contacts,
                 "blocker":asdict(result.hit) if result.hit else None,
                 "target_error_mm":result.errors_mm,"planning_ms":round(result.runtime_ms,2)})
    c.follow(result)
    return result


for key in POSES:
    for sides in (("L",),("R",),SIDES):
        c.display(c.seed)
        req, expected = preset(key,sides)
        result = sample(key+":"+"".join(sides),req,sides,expected)
        if key.endswith("_probe"):
            check(key+"/inside target limited "+str(sides), result.status=="LIMITED" and len(result.poses)>2)
        elif key in ("hips","skirt","pelvis"):
            check(key+"/intended proxy contact "+str(sides), result.status=="CONTACT")
        elif key in ("rest","rear","waist"):
            check(key+"/reachable "+str(sides), result.status=="REACHED")
        elif key=="across" and len(sides)==1:
            check(key+"/reachable "+str(sides), result.status=="REACHED")
        print("C_PRESET",key,sides,result.status,result.policy,rows[-1]["mesh_peak"],flush=True)

# Reproduce original proposed joint controls with the earlier angle values,
# keeping the old controller and rejected geometry outside the tested process.
# Send the resulting wrist positions through the new body command port.
legacy = {
    "guard.skirt":{"L":{"abd":8,"flex":-17,"elbow":11,"horiz":33}},
    "guard.rear":{"R":{"abd":13,"flex":-35,"elbow":65,"horiz":35}},
    "guard.intersect":{s:{"abd":41.945,"flex":67.178,"elbow":95.501,
                         "horiz":53.299,"roll":.520,"twist":16.585,
                         "dev":.806 if s=="L" else 3.567,"wrist":3.639 if s=="L" else 6.254} for s in SIDES},
}
legacy_rows = []
for name,joints in legacy.items():
    m.body.data.shape_keys.key_blocks["M1_1B_DistalShape"].value = 0.
    m.raw(m.rotations(joints),{})
    m.close_armholes()
    request = Command(wrist_targets={s:tuple(m.rig.matrix_world@m.rig.pose.bones["hand_"+s].head) for s in joints})
    before = screen.check()
    c.display(c.seed)
    result = sample(name,request,tuple(joints))
    legacy_rows.append({"case":name,"exact_legacy_joint_pose_mesh":before,"ported_wrist_result":rows[-1]})
    print("C_HISTORICAL",name,before,result.status,rows[-1]["mesh_peak"],flush=True)

for key in ("skirt_probe","hip_probe","rear_probe"):
    c.display(c.seed)
    req, _ = preset(key,("L",))
    result = sample(key+":comparison",req,("L",),handle=False)
    check(key+"/disabled detects entering",result.status=="COMPARISON PENETRATION" and result.hit)

rng = random.Random(71107)
for i in range(16):
    sides = (("L",),("R",),SIDES)[i%3]
    c.display(c.seed)
    goals = {s:((1 if s=="L" else -1)*rng.uniform(.275,.348),rng.uniform(-.198,-.092),
                rng.uniform(1.12,1.35)) for s in sides}
    result = sample(f"unseen:{i+1}",Command(wrist_targets=goals),sides,geometry=i%3==0)
    check(f"unseen:{i+1} reachable and not frozen",result.status=="REACHED" and len(result.poses)>1)
c.display(c.seed)
out = sample("outside",Command(wrist_targets={"L":(0,-3,1.41)}),("L",),geometry=False)
check("unreachable is explicitly reported",out.status in {"LIMITED","UNREACHABLE"} and out.errors_mm["L"]>1000)
check("switched route around garment",any(x["case"]=="rear:L" and x["status"]=="REACHED"
                                           and x["path"]!="direct" for x in rows))
check("rig matches analytical FK within 0.02 mm",max(fks)<.00002)
# Repeat forward/rear changes from the actual previous endpoint.
c.display(c.seed)
for i,key in enumerate(("rest","rear","rest","hips","rest","rear","rest"),1):
    req, expected = preset(key,SIDES)
    route = sample(f"continuous-cycle:{i}:{key}",req,SIDES,expected)
    check(f"cycle {i} advances without a reset",len(route.poses)>1 and route.status in {"REACHED","CONTACT"})
for row in rows:
    if row["handled"]:
        mesh = row["mesh_peak"]
        check(row["case"]+" / independent mesh clear",
              not any(mesh[n] for n in ("L:body","L:clothing","R:body","R:clothing","opposing limbs")))
for row in legacy_rows:
    check(row["case"]+" / original intersection reproduced",any(row["exact_legacy_joint_pose_mesh"].values()))

resources = {"planning_median_ms":median(plan_times),"planning_max_ms":max(plan_times),
             "evaluated_pose_update_median_ms":median(display_times),"evaluated_pose_update_max_ms":max(display_times)}
counts = Counter("PASS" if value else "FAIL" for value in claims.values())
out = {"checks":claims,"counts":dict(counts),"blender":bpy.app.version_string,
       "route_status_counts":dict(Counter(x["status"] for x in rows)),
       "routes_evaluated":len(rows),"mesh_snapshots":sum(x["mesh_samples"] for x in rows),
       "collider_pieces":len(c.solids),"limb_spheres_per_side":len(c.arms["L"].members),
       "max_wrist_fk_error_mm":max(fks)*1000,"timing":resources,"legacy":legacy_rows,"routes":rows}
(HERE/"contact_verification.json").write_text(json.dumps(out,indent=2)+"\n",encoding="utf-8")
print("C_REPORT",counts,resources,[k for k,v in claims.items() if not v],flush=True)
if not all(claims.values()):
    raise SystemExit(4)

