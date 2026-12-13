"""Reopen the staged asset, exercise the live solver, and independently screen skin."""
from collections import Counter
import importlib.util
import json
from math import degrees
from pathlib import Path
import sys
from time import perf_counter

import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE),str(HERE.parent/"movement_lab")]
from mesh_screen import Screen, bind_controller, get_points
from black_prince_movement_lab.anatomical import AnatomicalController, REGIONS, SurfaceIntent
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.contact_motion import SIDES, preset

motion = get_motion()
legacy = bind_controller(motion)
ctl = AnatomicalController(motion)
verify = Screen(motion)
sc = bpy.context.scene
capture = "--render" in sys.argv
out = HERE/"views"
out.mkdir(exist_ok=True)
views = (("front",(0,-1,.04)),("side",(1,0,.05)),("rear",(0,1,.04)),("quarter",(.87,-1,.24)))
if capture:
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x = 498
    sc.render.resolution_y = 480
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    shading = sc.display.shading
    shading.light = "STUDIO"
    shading.color_type = "OBJECT"
    shading.show_shadows = False
    shading.show_cavity = True
    shading.cavity_type = "BOTH"
    motion.body.color = (.77,.55,.46,1.)
    motion.cloth.color = (.225,.31,.47,1.)
    for obj in sc.objects:
        if obj.type=="MESH" and obj.name.startswith("BP8 "):
            obj.hide_render = True
    cam = bpy.data.objects.new("R1 camera",bpy.data.cameras.new("R1 camera"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"


def renders(name,z=1.162):
    if not capture:
        return
    center = Vector((0.,-.03,z))
    cam.data.ortho_scale = .975
    for name_view,direction in views:
        cam.location = center+2*Vector(direction).normalized()
        cam.rotation_euler = (center-cam.location).to_track_quat("-Z","Y").to_euler()
        sc.render.filepath = str(out/f"{name}_{name_view}.png")
        bpy.ops.render.render(write_still=True)


def sample_mesh():
    return np.concatenate([get_points(motion.body).ravel(),get_points(motion.cloth).ravel()])


def measure(path, sample_every=1):
    maxima = {}
    check_times = []
    violations = []
    for i,p in enumerate(path.poses):
        if i%sample_every and i!=len(path.poses)-1:
            continue
        t = perf_counter()
        ctl.display(p)
        data = verify.check()
        check_times.append((perf_counter()-t)*1000)
        for key,v in data.items():
            maxima[key] = max(maxima.get(key,0),v)
        if any(data.get(key,0) for key in ("L:body","R:body","L:clothing","R:clothing","opposing limbs")):
            violations.append({"sample":i,"surface_pairs":data})
    ctl.follow(path)
    return maxima,len(check_times),violations


def saved_rest():
    legacy.display(legacy.seed)
    request, contacts = preset("rest",SIDES)
    c_route = legacy.plan(request,contacts=contacts)
    legacy.display(c_route.poses[-1])
    reference = sample_mesh()
    ctl.display(ctl.seed)
    r1_route = ctl.plan(request,contacts=contacts)
    ctl.follow(r1_route)
    current = sample_mesh()
    phase = float(abs(reference-current).max())
    if capture:
        renders("rest_preserved")
    return {"baseline":c_route.status,"candidate":r1_route.status,"expected": "REACHED",
            "max_evaluated_mesh_error_m":phase,"pass":phase==0. and r1_route.status==c_route.status=="REACHED"}


summary = {"cases":[],"rest":saved_rest(),"asset":bpy.data.filepath,"reviews":"Owner NOT TESTED"}
if capture:
    ctl.display(ctl.seed)
    renders("A_pose")
for region in REGIONS:
    # Verify each side independently, including the contralateral reach, before the paired route.
    for sides in (("L",),("R",),SIDES):
        key = region+"_"+"".join(sides)
        ctl.display(ctl.seed)
        route = ctl.plan_intents([SurfaceIntent(side,region) for side in sides])
        targets = dict(ctl.last_targets)
        e = dict(ctl.last_anatomy)
        collision, samples, violations = measure(route)
        angular_error = {}
        thumb_position = {}
        fk_error = {}
        for side in sides:
            pose_index = route.witness.get(side,len(route.poses)-1)
            ctl.display(route.poses[pose_index])
            pose = route.poses[pose_index][SIDES.index(side)]
            if side not in e:
                continue
            arm = ctl.arms[side]
            wrist,finger,radial,palm = ctl.palm_frame(side,pose)
            live = motion.rig.matrix_world.to_quaternion()@arm.limb.hand.matrix.to_quaternion()@arm.limb.hand.bone.matrix_local.to_quaternion().inverted()
            angular_error[side]=max(degrees((live@arm.limb.palm).angle(palm)),
                                    degrees((live@arm.limb.axis).angle(finger)))
            fk_error[side]=(motion.rig.matrix_world@arm.limb.hand.head-wrist).length*1000
            thumb = motion.rig.pose.bones["thumb3_"+side].tail-motion.rig.pose.bones["middle1_"+side].head
            thumb_position[side]=thumb.y*1000
        metrics_pass = (route.status in {"ANATOMICAL CONTACT","ANATOMICAL REACH","ALTERNATING REACH"} and not violations and
                        bool(e) and max(angular_error.values(),default=90.)<.2 and
                        max(fk_error.values(),default=100.)<.2)
        if region=="across" and len(sides)==1 and e:
            side=sides[0]
            metrics_pass &= e[side]["palm_m"][0]*(-1 if side=="L" else 1)>.050
        summary["cases"].append({"case":key,"target_sides":sides,"pose_status":route.status,
             "technical_pose_pass":metrics_pass,"collision_pass":not violations,"route_policy":route.policy,
             "planned_poses":len(route.poses),"mesh_samples":samples,"mesh_peak":collision,"intersections":violations,
             "angle_fk_error_deg":angular_error,"wrist_fk_error_mm":fk_error,"thumb_behind_mcp_mm":thumb_position,
             "planning_ms":route.runtime_ms,"contacts":e})
        print("R1_CHECK",key,route.status,metrics_pass,"colliding samples",len(violations),
              "gap",[round(v["palm_gap_mm"],2) for v in e.values()],round(route.runtime_ms),flush=True)
        if capture:
            if route.witness:
                ctl.display(route.poses[route.witness["L"]])
                renders(key+"_left_apex")
            for j,f in (("mid",.5),("final",1.)):
                ctl.follow(route,f)
                renders(key+"_"+j)
    if capture:
        legacy.display(legacy.seed)
        request,contacts=preset(region,("L",) if region=="across" else SIDES)
        old=legacy.plan(request,contacts=contacts)
        legacy.follow(old)
        renders(region+"_before")

for region,height,az in (("skirt",-.008,8.),("across",.012,7.),("pelvis",.008,-6.)):
    ctl.display(ctl.seed)
    route=ctl.plan_intents([SurfaceIntent("R",region,height,az, curl=.11)])
    e=dict(ctl.last_anatomy)
    collision,samples,violations=measure(route)
    summary["cases"].append({"case":region+"_unseen","pose_status":route.status,"collision_pass":not violations,
            "technical_pose_pass":route.status in {"ANATOMICAL CONTACT","ANATOMICAL REACH","ALTERNATING REACH"} and not violations,
            "mesh_samples":samples,"intersections":violations,"contacts":e,"planning_ms":route.runtime_ms})
ctl.display(ctl.seed)
request, contacts=preset("skirt_probe",SIDES)
raw=ctl.plan(request,contacts=contacts,handling=False)
_,raw_samples,raw_hits=measure(raw)
ctl.display(ctl.seed)
guard=ctl.plan(request,contacts=contacts,handling=True)
_,guard_samples,guard_hits=measure(guard)
summary["diagnostic"]={"handling_off":{"status":raw.status,"samples":raw_samples,"intersecting":len(raw_hits)},
                       "handling_on":{"status":guard.status,"samples":guard_samples,"intersecting":len(guard_hits)},
                       "pass":bool(raw_hits) and not guard_hits and guard.status=="LIMITED"}
summary["pose_statuses"]=dict(Counter(row["pose_status"] for row in summary["cases"]))
summary["technical_pose_passes"]=sum(row["technical_pose_pass"] for row in summary["cases"])
summary["collision_cases_with_intersection"]=[row["case"] for row in summary["cases"] if not row["collision_pass"]]
summary["no_motion_cases"]=[row["case"] for row in summary["cases"] if row.get("planned_poses")==1]
(HERE/"anatomical_verification.json").write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
print("R1_CHECK_SUMMARY",summary["pose_statuses"],summary["technical_pose_passes"],
      summary["collision_cases_with_intersection"],summary["rest"],summary["diagnostic"],flush=True)
if not summary["rest"]["pass"] or not summary["diagnostic"]["pass"] or summary["collision_cases_with_intersection"]:
    raise SystemExit(9)

