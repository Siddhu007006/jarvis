"""Fresh Blender process verifies model topology, motor playback and rendered shoulders."""
from ctypes import Structure, byref, c_size_t, sizeof, windll
from ctypes.wintypes import DWORD
from pathlib import Path
from math import acos, degrees
from random import Random
import runpy
from statistics import median
import sys
from time import perf_counter

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"verification")]
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates
from BlackPrince.shoulder21.profile import ShoulderGoal, ShoulderMove, engine, key, SIDES
from BlackPrince.shoulder21.surface import RimCorrective, mirror, normals, rim_gaps, triangles

OUT = ROOT/"staging/UES-2.1/verification"
MASTER = ROOT/"BlackPrince_Master.blend"
BODY = load_anatomy()
FOUNDATION = runpy.run_path(str(ROOT/"ues/verify_blender.py"), run_name="shoulder_detach")


class Memory(Structure):
    _fields_ = [("cb",DWORD),("faults",DWORD), *((name,c_size_t) for name in (
        "peak_ws","ws","peak_paged","paged","peak_nonpaged","nonpaged","pagefile","peak_pagefile","private"))]


def memory_sample():
    values = Memory()
    values.cb = sizeof(values)
    # The signed -1 pseudohandle needs pointer width on 64-bit Windows.
    from ctypes import c_void_p
    if not windll.psapi.GetProcessMemoryInfo(c_void_p(-1),byref(values),values.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return {"working_set_bytes":values.ws,"private_bytes":values.private}


def stats(samples):
    return {"samples":len(samples),"median":float(median(samples)),
            "p95":float(np.percentile(samples,95)),"max":float(max(samples))}


def region(obj, bind, side):
    pivot=np.array(BODY.fk()[key(side,"upper_arm")].position_m)
    distance=np.linalg.norm(bind-pivot,axis=1)
    faces=triangles(obj)
    return faces[np.all(distance[faces]<.13,axis=1)]


def tree(points, faces):
    used,indices=np.unique(faces,return_inverse=True)
    return BVHTree.FromPolygons(points[used].tolist(),indices.reshape(-1,3).tolist(),all_triangles=True)


def mesh_report(skin,cloth,bind_body,bind_cloth,patches):
    result={"front_rim_gaps_m":rim_gaps(skin,cloth),"regions":{}}
    for side,(indices,garment) in patches.items():
        original=normals(bind_body,indices)
        recent=normals(skin,indices)
        ref=np.linalg.norm(original,axis=1)
        ratio=np.linalg.norm(recent,axis=1)[ref>1e-12]/ref[ref>1e-12]
        skin_bvh=tree(skin,indices)
        cloth_bvh=tree(cloth,garment)
        crossed=set()
        for a,b in skin_bvh.overlap(skin_bvh):
            if a>=b:
                continue
            dist=np.linalg.norm(skin[indices[a]][:,None,:]-skin[indices[b]][None,:,:],axis=-1)
            orig=np.linalg.norm(bind_body[indices[a]][:,None,:]-bind_body[indices[b]][None,:,:],axis=-1)
            # Exclude shared or bind-coincident corners and evaluated coincidence.
            if orig.min()>2e-5 and dist.min()>2e-6:
                crossed.add((a,b))
        result["regions"][side]={"skin_triangles":len(indices),"cloth_triangles":len(garment),
          "skin_area_ratio_p05":float(np.percentile(ratio,5)),
          "skin_area_ratio_min":float(ratio.min()),"skin_area_under_half_count":int((ratio<.5).sum()),
          "skin_self_surface_candidate_pairs":len(crossed),
          "skin_cloth_surface_candidate_pairs":len(skin_bvh.overlap(cloth_bvh))}
    return result


def render(scene,skin,cloth,angle,variant,views):
    scene.render.engine="BLENDER_WORKBENCH"
    scene.display.shading.light="STUDIO"
    scene.display.shading.studiolight_rotate_z=.30
    scene.display.shading.color_type="OBJECT"
    scene.display.shading.show_shadows=True
    scene.display.shading.show_cavity=True
    scene.display.shading.cavity_type="BOTH"
    scene.display.shading.background_type="WORLD"
    scene.world.color=(.09,.09,.09)
    scene.render.resolution_x=420
    scene.render.resolution_y=365
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    skin.color=(.86,.61,.49,1.)
    cloth.color=(.23,.32,.47,1.)
    camera=scene.camera
    if camera is None or not camera.name.startswith("UES21 Camera"):
        camera=bpy.data.objects.new("UES21 Camera",bpy.data.cameras.new("UES21 Camera"))
        scene.collection.objects.link(camera)
        scene.camera=camera
    camera.data.type="ORTHO"
    camera.data.ortho_scale=.58
    center=Vector((0.,-.005,1.412))
    for mode in ("skin","dressed"):
        for obj in scene.objects:
            obj.hide_render=obj!=skin and (mode=="skin" or obj!=cloth)
        for name,direction in views.items():
            camera.location=center+Vector(direction).normalized()*2.
            camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
            scene.render.filepath=str(OUT/"renders"/f"{angle}-{variant}-{mode}-{name}.png")
            bpy.ops.render.render(write_still=True)


def apply_target(rig,motor,correct,goal_a,goal_b,timer=None,watch=None):
    result=motor.submit("verify",ShoulderMove(goal_a,goal_b,.32).compile(motor))
    assert result.status=="accepted",result
    while motor.active:
        start=perf_counter()
        result=motor.tick(1/30)
        mirror(rig,motor)
        correct.update(bpy.context)
        if timer is not None:
            timer.append((perf_counter()-start)*1000)
        if watch:
            watch(motor)
    assert result.status=="reached",result


def fold_study(rig,motor,correct,skin,cloth,a,b,patches):
    """Test whether changing GH axial rotation alone can unload the visible fold."""
    report={}
    for axial in (-15.,0.,15.):
        goal=ShoulderGoal(160.,0.,axial)
        apply_target(rig,motor,correct,goal,goal)
        posed=coordinates(skin)
        report[str(axial)]=mesh_report(posed,coordinates(cloth),a,b,patches)
        for side,(faces,_) in patches.items():
            ref=np.linalg.norm(normals(a,faces),axis=1)
            now=np.linalg.norm(normals(posed,faces),axis=1)
            ratio=np.divide(now,ref,out=np.full_like(now,np.inf),where=ref>1e-12)
            lowest=np.argsort(ratio)[:8]
            report[str(axial)]["regions"][side]["compressed_vertex_faces"]=[
                {"vertices":[int(v) for v in faces[i]],"area_ratio":float(ratio[i]),
                 "dominant_skin_groups":[skin.vertex_groups[max(skin.data.vertices[int(v)].groups,
                     key=lambda g:g.weight).group].name for v in faces[i]]} for i in lowest]
        render(bpy.context.scene,skin,cloth,"forward_160",f"axial-{axial:+g}",
               {"rear":(0,1,.025),"three-quarter":(.67,-1,.23)})
    atomic_json(OUT/"axial_fold_study.json",report)
    from BlackPrince.shoulder21.fold_trial import PosteriorTrial
    trial=PosteriorTrial(skin,rig,a)
    report={}
    for e in (135.,150.,160.):
        trial.shape.value=0.
        goal=ShoulderGoal(e,0.)
        apply_target(rig,motor,correct,goal,goal)
        before=coordinates(skin)
        garment=coordinates(cloth)
        active=trial.apply(before)
        bpy.context.view_layer.update()
        after=coordinates(skin)
        report[str(e)]={"trial":active,"before":mesh_report(before,garment,a,b,patches),
                         "after":mesh_report(after,garment,a,b,patches),
                         "max_m":float(np.linalg.norm(after-before,axis=1).max())}
        render(bpy.context.scene,skin,cloth,f"forward_{e:g}","posterior-trial",
               {"rear":(0,1,.025),"three-quarter":(.67,-1,.23)})
    trial.close()
    atomic_json(OUT/"posterior_trial.json",report)


def main():
    OUT.mkdir(exist_ok=True,parents=True)
    (OUT/"renders").mkdir(exist_ok=True)
    original_hash=sha(MASTER)
    bpy.ops.wm.open_mainfile(filepath=str(MASTER),use_scripts=False)
    assert sha(MASTER)==BODY.source_sha256==original_hash
    rig=FOUNDATION["detached"](bpy.context.scene)
    for obj in bpy.context.scene.objects:
        if obj.type=="MESH" and obj.data.shape_keys:
            for shape in tuple(obj.data.shape_keys.key_blocks)[1:]:
                shape.value=0.
    bpy.context.view_layer.update()
    skin=bpy.data.objects["body"]
    cloth=bpy.data.objects["cloth1"]
    a,b=coordinates(skin),coordinates(cloth)
    correct=RimCorrective(skin,cloth,rig)
    patches={side:(region(skin,a,side),region(cloth,b,side)) for side in SIDES}
    motor=engine(BODY)
    correct.update(bpy.context,neutral=True)
    assert np.array_equal(a,coordinates(skin)) and np.array_equal(b,coordinates(cloth))
    base_metrics=mesh_report(a,b,a,b,patches)
    if "--fold-study" in sys.argv:
        fold_study(rig,motor,correct,skin,cloth,a,b,patches)
        correct.close()
        assert sha(MASTER)==original_hash
        return
    rng=Random(372121)
    shown=[]
    for e in (25.,30.,60.,90.,120.,135.,150.,155.,160.):
        shown.append((f"lateral_{e:g}",ShoulderGoal(e,90.),ShoulderGoal(e,90.)))
        shown.append((f"forward_{e:g}",ShoulderGoal(e,0.),ShoulderGoal(e,0.)))
    shown.extend((("left",ShoulderGoal(105.,38.,17.,4.,-3.),ShoulderGoal()),
                  ("right",ShoulderGoal(),ShoulderGoal(118.,67.,-18.,-2.,7.)),
                  ("extension",ShoulderGoal(50.,117.,12.),ShoulderGoal(58.,111.,-16.)),
                  ("girdle",ShoulderGoal(90.,90.,0.,7.,9.,8.),ShoulderGoal(90.,90.,0.,-7.,-9.,-8.))))
    for i in range(6):
        shown.append((f"generated_{i+1}",*(ShoulderGoal(rng.uniform(65,147),rng.uniform(8,87),
                      rng.uniform(-16,16),rng.uniform(-3,3),rng.uniform(-5,5),rng.uniform(-4,4)) for _ in SIDES)))
    times=[]
    outcomes=[]
    frame={}
    physical_checks={s:0. for s in ("position_m","angular_deg","max_step_m","rms_step_m")}
    frames=0
    rss=[]
    continuous_rim=revisions=0
    previous_skin=a

    def check_motion(m):
        nonlocal frames,continuous_rim,revisions,previous_skin
        frames+=1
        revisions+=int(frame.get("revision")!=m.state.revision)
        frame["revision"]=m.state.revision
        for side in SIDES:
            goal=m.kinematics.anatomy.decode(side,m.state)
            seg=BODY.segments[key(side,"upper_arm")]
            actual=rig.pose.bones[seg.bone]
            expected=m.state.pose.transforms[key(side,"upper_arm")]
            physical_checks["position_m"]=max(physical_checks["position_m"],
                                              (actual.head-Vector(expected.position_m)).length)
            up=(actual.tail-actual.head).normalized().dot(Vector((0.,0.,-1.)))
            elevation=degrees(acos(max(-1.,min(1.,up))))
            physical_checks["angular_deg"]=max(physical_checks["angular_deg"],
                                               abs(goal.elevation_deg-elevation))
        now=coordinates(skin)
        d=np.linalg.norm(now-previous_skin,axis=1)
        physical_checks["max_step_m"]=max(physical_checks["max_step_m"],float(d.max()))
        physical_checks["rms_step_m"]=max(physical_checks["rms_step_m"],float(np.sqrt(np.mean(d*d))))
        previous_skin=now
        continuous_rim+=int(correct.shape.value>0.)
        if frames%25==0:
            rss.append({"frame":frames,**memory_sample()})

    render_views={"front":(0,-1,.025),"side":(1,0,.02),"rear":(0,1,.025),"three-quarter":(.67,-1,.23)}
    render_labels=("lateral_150","forward_160")
    for name,left,right in shown:
        apply_target(rig,motor,correct,left,right,times,check_motion)
        assert tuple(motor.feedback.to_wire()["clearance"])==()
        print("UES21_CASE",name,frames,flush=True)
        corrected=coordinates(skin)
        garment=coordinates(cloth)
        active=dict(correct.last)
        correct.shape.value=0.
        bpy.context.view_layer.update()
        plain=coordinates(skin)
        assert np.array_equal(garment,coordinates(cloth))
        change=np.linalg.norm(corrected-plain,axis=1)
        assert set(np.flatnonzero(change>2e-7))<=set(correct.indices)
        assert change.max()<=.00501
        outcomes.append({"case":name,"feedback":motor.kinematics.anatomy.feedback(motor.state),
          "corrective":active,"max_displacement_m":float(change.max()),
          "plain":mesh_report(plain,garment,a,b,patches),"corrected":mesh_report(corrected,garment,a,b,patches)})
        if name in render_labels:
            humerus=engine(BODY,coupled=False)
            apply_target(rig,humerus,correct,left,right)
            correct.shape.value=0.
            bpy.context.view_layer.update()
            render(bpy.context.scene,skin,cloth,name,"humerus-only",render_views)
            mirror(rig,motor)
            bpy.context.view_layer.update()
            render(bpy.context.scene,skin,cloth,name,"coupled-no-rim",render_views if name=="lateral_150" else {"front":render_views["front"]})
            correct.update(bpy.context)
            render(bpy.context.scene,skin,cloth,name,"coupled-rim",render_views)
        else:
            correct.update(bpy.context)
        previous_skin=coordinates(skin)
    motor.reset("verify")
    mirror(rig,motor)
    correct.update(bpy.context,neutral=True)
    neutral_error=float(np.max(abs(coordinates(skin)-a)))
    cloth_error=float(np.max(abs(coordinates(cloth)-b)))
    assert neutral_error<2e-7 and cloth_error<2e-7
    correct.close()
    assert sha(MASTER)==original_hash
    assert physical_checks["position_m"]<1e-5 and physical_checks["angular_deg"]<.12,physical_checks
    atomic_json(OUT/"shoulder.json",{"schema":"mk37.ues2.shoulder_verification/1","master_sha256":original_hash,
         "blender":bpy.app.version_string,"frames":frames,"revisions":revisions,"rim_active_frames":continuous_rim,
         "motor_mirror_corrective_ms":stats(times),"sampled_process_memory":rss,"control_errors":physical_checks,
         "neutral_max_skin_error_m":neutral_error,"neutral_max_garment_error_m":cloth_error,
         "neutral":base_metrics,"cases":outcomes,
         "interpretation":"BVH triangle-pair candidates, not penetration depth or continuous collision clearance"})
    print("UES21 PASS CONTROL",len(outcomes),frames,stats(times),physical_checks,flush=True)


if __name__=="__main__":
    main()
