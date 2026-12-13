"""Independent Blender evaluation of arm kinematics, deformation and scoped renders."""
from pathlib import Path
from random import Random
import runpy
from statistics import median
import sys
from time import perf_counter

import bpy
from mathutils import Vector
import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"verification")]
from BlackPrince.arm22.profile import ArmMove, ElbowGoal, engine
from BlackPrince.arm22.surface import ArmCorrective, CAP_M, mirror, magnitude
from BlackPrince.shoulder21.profile import ShoulderGoal, key
from BlackPrince.shoulder21.surface import normals, triangles
from BlackPrince.ues.anatomy import load_anatomy, inverse, multiply, rotate
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates

OUT = ROOT/"staging/UES-2.2/verification"
MASTER = ROOT/"BlackPrince_Master.blend"
DETACH = runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="arm_detach")["detached"]


def region(points, faces, frame):
    relative = points-frame.origin
    axial = relative @ frame.axis
    radial = magnitude(relative-axial[:,None]*np.asarray(frame.axis))
    masks = {"elbow":(abs(axial)<.066)&(radial<.073),
             "forearm":(axial>.025)&(axial<frame.length-.006)&(radial<.065)}
    return {k:faces[np.all(mask[faces],axis=1)] for k,mask in masks.items()}


def compression(before, coords, faces):
    ref = magnitude(normals(before,faces))
    area = magnitude(normals(coords,faces))
    valid = ref > 1e-8
    ratio = area[valid]/ref[valid]
    return {"faces":int(valid.sum()), "min":float(min(ratio)), "p05":float(np.percentile(ratio,5)),
            "under_32_percent":int((ratio<.32).sum()),"under_half":int((ratio<.5).sum())}


def section_metrics(bind, pose, model, side, state):
    frame = model.arms[side]
    rel = bind-frame.origin
    t = (rel @ frame.axis)/frame.length
    tree = state.pose.transforms
    rotation = multiply(tree[frame.lower].orientation_xyzw,inverse(model.bind[frame.lower].orientation_xyzw))
    axis = np.array(rotate(rotation,frame.axis))
    reference = np.array(rotate(rotation,frame.radial))
    origin = np.asarray(tree[frame.lower].position_m)
    rows = []
    for lo,hi in ((.1,.28),(.34,.55),(.60,.83),(.84,.98)):
        pick = (t>=lo)&(t<hi)
        rest = rel[pick]-t[pick,None]*frame.length*np.array(frame.axis)
        choice = magnitude(rest)<.066
        points = pose[pick][choice]-origin
        if not len(points):
            continue
        rest = rest[choice]
        observed = points-(points @ axis)[:,None]*axis
        original = np.column_stack((rest@frame.radial, rest@np.cross(frame.axis,frame.radial)))
        now = np.column_stack((observed@reference, observed@np.cross(axis,reference)))
        cov = (original.T@now)
        roll = np.degrees(np.arctan2(cov[0,1]-cov[1,0],cov[0,0]+cov[1,1]))
        rows.append({"shaft_fraction":[lo,hi],"vertices":len(points),"estimated_roll_deg":float(roll),
            "median_radius_ratio":float(np.median(magnitude(now)/np.maximum(magnitude(original),1e-6)))})
    return rows


def render(context, body, rig, model, label, *, side="left"):
    scene = context.scene
    mesh_objects = [obj for obj in scene.objects if obj.type=="MESH"]
    saved = {o:o.hide_render for o in mesh_objects}
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "OBJECT"
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = "BOTH"
    scene.render.resolution_x = 430
    scene.render.resolution_y = 350
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    body.color = (.82,.59,.49,1.)
    cloth = bpy.data.objects["cloth1"]
    cloth.color = (.28,.38,.57,1.)
    camera = scene.camera
    if camera is None or camera.name!="UES22 Proof":
        camera = bpy.data.objects.new("UES22 Proof",bpy.data.cameras.new("UES22 Proof"))
        scene.collection.objects.link(camera)
        scene.camera=camera
    camera.data.type="ORTHO"
    camera.data.ortho_scale=.48
    arm = model.arms[side]
    pivot = rig.pose.bones[model.segments[arm.lower].bone].head
    wrist = rig.pose.bones[model.segments[arm.hand].bone].head
    focus = pivot.lerp(wrist,.28)
    directions = {"front":(0,-1,.05),"side":((1 if side=="left" else -1),0,.1),
                  "rear":(0,1,.10),"three-quarter":((.7 if side=="left" else -.7),-1,.4)}
    for mode in ("skin","dressed"):
        for o in mesh_objects:
            o.hide_render = (o!=body if mode=="skin" else saved[o])
        for view,direction in directions.items():
            camera.location = focus+Vector(direction).normalized()*2.
            camera.rotation_euler = (focus-camera.location).to_track_quat("-Z","Y").to_euler()
            scene.render.filepath = str(OUT/"renders"/f"{label}-{mode}-{view}.png")
            bpy.ops.render.render(write_still=True)
    for o,hide in saved.items():
        o.hide_render=hide


def main():
    (OUT/"renders").mkdir(parents=True,exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(MASTER),use_scripts=False)
    body_model = load_anatomy()
    digest = sha(MASTER)
    assert digest == body_model.source_sha256
    rig = DETACH(bpy.context.scene)
    body = bpy.data.objects["body"]
    cloth = bpy.data.objects["cloth1"]
    for obj in bpy.context.scene.objects:
        if obj.type=="MESH" and obj.data.shape_keys:
            for shape in tuple(obj.data.shape_keys.key_blocks)[1:]:
                shape.value=0.
    context = bpy.context
    context.view_layer.update()
    bind = coordinates(body)
    cloth_bind = coordinates(cloth)
    m = engine(body_model)
    model = m.kinematics.anatomy
    correction = ArmCorrective(body,rig,model)
    zones = {side:region(bind,triangles(body),frame) for side,frame in model.arms.items()}
    support = set().union(*(set(p.indices) for p in correction.patches.values()))
    assert all(z.size for side in zones.values() for z in side.values())
    rest = {s:f.bind_goal for s,f in model.arms.items()}
    a = lambda f,p=30.:ElbowGoal(f,p)
    right_angle = ShoulderGoal(52.,51.,8.)
    left_angle = ShoulderGoal(64.,47.,-7.)
    cases = []
    for flexion in (0.,25.,45.,75.,100.,120.,130.,138.):
        cases.append((f"elbow_{flexion:g}",ArmMove(a(flexion),a(flexion),speed=.40)))
    cases.extend((("left_pronation",ArmMove(a(75.,70.),rest["right"],speed=.40)),
        ("left_supination",ArmMove(a(75.,-68.),rest["right"],speed=.40)),
        ("right_pronation",ArmMove(rest["left"],a(82.,70.),speed=.40)),
        ("right_supination",ArmMove(rest["left"],a(82.,-68.),speed=.40)),
        ("deep_supination",ArmMove(a(138.,-60.),a(130.,-62.),speed=.40)),
        ("deep_pronation",ArmMove(a(138.,72.),a(138.,72.),speed=.40)),
        ("combined",ArmMove(a(108.,-40.),a(95.,54.),left_angle,right_angle,.40))))
    for i in range(3):
        cases.extend(((f"repeat_up_{i}",ArmMove(a(116.,5.),a(108.,30.),speed=.40)),
                      (f"repeat_down_{i}",ArmMove(a(29.,61.),a(28.,-20.),speed=.40))))
    rng = Random(130422)
    for i in range(7):
        arms = [a(rng.uniform(12.,135.),rng.uniform(-52.,66.)) for _ in range(2)]
        shoulders = [ShoulderGoal(rng.uniform(44.,113.),rng.uniform(14.,87.),rng.uniform(-12.,12.))
                     for _ in range(2)]
        cases.append((f"held_out_{i+1}",ArmMove(*arms,*shoulders,.40)))
    endpoints = []
    issue_cases = []
    frames, times = 0,[]
    error = {"wrist_m":0.,"flexion_deg":0.,"pronation_deg":0.,"undriven_pose_m":0.}
    prior_skin = bind
    max_vertex_step = 0.
    for name,request in cases:
        r = m.submit("verify",request.compile(m))
        assert r.status=="accepted", (name,r)
        while m.active:
            start = perf_counter()
            r = m.tick(1/30)
            mirror(rig,m)
            correction.update(context,model.goals(m.state))
            times.append((perf_counter()-start)*1000)
            frames += 1
            current = coordinates(body)
            max_vertex_step = max(max_vertex_step,float(magnitude(current-prior_skin).max()))
            prior_skin = current
            for side,frame in model.arms.items():
                actual = {k:rig.pose.bones[model.segments[k].bone] for k in (frame.upper,frame.lower,frame.hand)}
                from BlackPrince.ues.anatomy import Transform
                physical = {k:Transform(tuple(b.head),(*tuple(b.matrix.to_quaternion())[1:],b.matrix.to_quaternion().w))
                            for k,b in actual.items()}
                g = model.goals(m.state)[side]
                f,p = frame.measure(physical)
                error["flexion_deg"] = max(error["flexion_deg"],abs(f-g.flexion_deg))
                error["pronation_deg"] = max(error["pronation_deg"],abs(p-g.pronation_deg))
                error["wrist_m"] = max(error["wrist_m"],(actual[frame.hand].head -
                                             Vector(m.state.pose.transforms[frame.hand].position_m)).length)
            for name_id in ("joint.head","joint.left_foot","joint.right_foot","joint.chest"):
                bone = rig.pose.bones[model.segments[name_id].bone]
                error["undriven_pose_m"]=max(error["undriven_pose_m"],
                                             (bone.head-Vector(model.bind[name_id].position_m)).length)
        assert r.status=="reached", (name,r)
        corrected = coordinates(body)
        garment = coordinates(cloth)
        correction.shape.value=0.
        context.view_layer.update()
        plain = coordinates(body)
        assert np.array_equal(coordinates(cloth),garment)
        changed = magnitude(plain-corrected)
        assert set(np.flatnonzero(changed>2e-7)) <= support and changed.max()<=CAP_M+.00012
        item = {"case":name,"motion":r.to_wire(),"feedback":model.feedback(m.state),
            "max_effect_m":float(changed.max()),"sides":{}}
        for side in model.arms:
            arm = model.arms[side]
            raw = {label:compression(bind,plain,fs) for label,fs in zones[side].items()}
            fixed = {label:compression(bind,corrected,fs) for label,fs in zones[side].items()}
            item["sides"][side]={"raw":raw,"corrected":fixed,"shape":correction.last[side],
                "raw_rings":section_metrics(bind,plain,model,side,m.state),
                "corrected_rings":section_metrics(bind,corrected,model,side,m.state)}
            if fixed["elbow"]["under_32_percent"]:
                issue_cases.append({"case":name,"side":side,"under_32_percent":fixed["elbow"]["under_32_percent"]})
        endpoints.append(item)
        if name in ("elbow_138","left_supination","right_supination","combined"):
            side = "right" if name=="right_supination" else "left"
            render(context,body,rig,model,name+"-raw",side=side)
            correction.update(context,model.goals(m.state))
            render(context,body,rig,model,name+"-corrected",side=side)
        else:
            correction.update(context,model.goals(m.state))
        print("UES22_CASE",name,frames,round(1000*changed.max(),3),flush=True)
    m.reset("verify")
    mirror(rig,m)
    correction.update(context,model.goals(m.state))
    neutral = float(np.max(np.abs(coordinates(body)-bind)))
    neutral_cloth = float(np.max(np.abs(coordinates(cloth)-cloth_bind)))
    assert neutral < 2e-7 and neutral_cloth < 2e-7
    assert error["wrist_m"] < 1e-5 and error["undriven_pose_m"] < 1e-5
    assert max(error["flexion_deg"],error["pronation_deg"])<.02
    correction.close()
    assert sha(MASTER)==digest
    atomic_json(OUT/"arm.json",{"master_sha256":digest,"blender":bpy.app.version_string,
         "evaluated_frames":frames,"endpoint_count":len(endpoints),"errors":error,
         "neutral_skin_error_m":neutral,"neutral_cloth_error_m":neutral_cloth,"max_vertex_step_m":max_vertex_step,
         "support_vertices":len(support),"median_tick_ms":median(times),"p95_tick_ms":float(np.percentile(times,95)),
         "max_tick_ms":max(times),"cases":endpoints,"compressed_case_sides":issue_cases})
    print("UES22_VERIFIED",frames,len(endpoints),error,flush=True)


if __name__ == "__main__":
    main()
