"""Measure evaluated bones and meshes on actual Blender viewport draws."""
from math import radians
import os
from pathlib import Path
from time import monotonic
import traceback

import blf
import bpy
from mathutils import Quaternion, Vector
import numpy as np

from BlackPrince.ues.publication import atomic_json
from BlackPrince.ues1.review import CASES
import ues1_live_lab as lab

KIND = os.environ["BLACKPRINCE_VISUAL_KIND"]
OUTPUT = Path(os.environ["BLACKPRINCE_VISUAL_CAPTURE"])
BODY = lab.engine().kinematics.anatomy
START = monotonic()
RUN = {"index":0,"phase":"enter","cases":{},"frames":[],"stills":{},"screenshot_time":0.}
DRAW = None
CASE_ORDER = tuple(case.key for case in CASES)


def bone_rows(rig, keys):
    bones = rig.pose.bones
    return {key:[list(row) for row in bones[BODY.segments[key].bone].matrix] for key in keys}


def mesh_rows(graph, meshes):
    data = {}
    for obj in meshes:
        evaluated = obj.evaluated_get(graph)
        verts = evaluated.data.vertices
        xyz = np.empty(len(verts)*3,dtype=np.float32)
        verts.foreach_get("co",xyz)
        matrix = np.asarray(evaluated.matrix_world,dtype=np.float32)
        data[obj.name] = xyz.reshape((-1,3)) @ matrix[:3,:3].T + matrix[:3,3]
    return data


def project(data, matrix, width, height):
    clip = data @ matrix[:,:3].T + matrix[:,3]
    ndc = clip[:,:3] / np.maximum(clip[:,3:4],1e-8)
    result = (ndc[:,:2]+1.) * np.array((width/2.,height/2.))
    return result,(clip[:,3]>0)&(np.abs(ndc)<=1.).all(axis=1)


def metrics(before, after, region, camera, right):
    matrix = np.asarray(camera,dtype=np.float32)
    keys = tuple(before)
    world,pixels = [],[]
    per_mesh = {}
    for mesh in keys:
        source,current = before[mesh],after[mesh]
        if source.shape!=current.shape:
            raise ValueError("Evaluated vertex count changed during playback")
        world_mm = np.linalg.norm(source-current,axis=1)*1000.
        start,initial_mask = project(source,matrix,region.width,region.height)
        end,final_mask = project(current,matrix,region.width,region.height)
        in_view = initial_mask & final_mask & (start[:,0]<right) & (end[:,0]<right)
        pixel = np.linalg.norm(start[in_view]-end[in_view],axis=1)
        world.append(world_mm)
        if len(pixel):
            pixels.append(pixel)
        per_mesh[mesh] = {"verts":len(source),"in_view":len(pixel),
                          "world_max_mm":float(np.max(world_mm,initial=0.)),
                          "projected_p99_px":float(np.percentile(pixel,99)) if len(pixel) else 0.,
                          "projected_max_px":float(np.max(pixel,initial=0.))}
    world = np.concatenate(world)
    pixels = np.concatenate(pixels) if pixels else np.zeros(1)
    return {"world_max_mm":float(np.max(world,initial=0.)),"world_p99_mm":float(np.percentile(world,99)),
            "projected_p99_px":float(np.percentile(pixels,99)),"projected_max_px":float(np.max(pixels,initial=0.)),
            "per_mesh":per_mesh}


def stage_read():
    guide = lab.guide()
    return (guide.phase,guide.message) if guide else ("ready","Starting pose")


def overlay(case):
    phase,message = stage_read()
    blf.size(0,21)
    blf.position(0,28,bpy.context.region.height-40,0)
    blf.color(0,1.,.90,.68,1.)
    blf.draw(0,f"{RUN['index']+1} / 7   {case.label}   |   Slow demo")
    blf.size(0,16)
    blf.position(0,28,bpy.context.region.height-67,0)
    blf.color(0,1.,1.,1.,1.)
    blf.draw(0,message)


def draw():
    observe = RUN.get("observe")
    if observe is None or bpy.context.area!=RUN["area"] or bpy.context.region.type!="WINDOW":
        return
    try:
        case = CASES[RUN["index"]]
        overlay(case)
        now = monotonic()
        revision = lab.engine().state.revision
        observe["draw_count"] += 1
        observe["draw_revisions"].add(revision)
        if now-observe["last_sample"]<.073:
            return
        area, region = bpy.context.area,bpy.context.region
        graph = bpy.context.evaluated_depsgraph_get()
        rig = lab.rig().evaluated_get(graph)
        visible_right = next((r.x-region.x for r in area.regions if r.type=="UI" and r.width>1),region.width)
        phase,message = stage_read()
        sample = metrics(observe["bind_mesh"],mesh_rows(graph,observe["mesh_objects"]),region,
                         area.spaces.active.region_3d.perspective_matrix,visible_right)
        sample.update(seconds=now-observe["started"],pose_revision=revision,guide_phase=phase,
                      status=lab.engine().feedback.status,
                      actuator_matrices_armature_space=bone_rows(rig,lab.engine().kinematics.actuators))
        observe["samples"].append(sample)
        observe["last_sample"] = now
        if sample["projected_p99_px"]>=observe["peak_px"]:
            observe["peak_px"] = sample["projected_p99_px"]
            observe["peak_bones"] = bone_rows(rig,BODY.segments)
            observe["peak_seconds"] = sample["seconds"]
        if observe["middle_bones"] is None and lab.engine().feedback.status=="executing" and lab.engine().feedback.progress>=.32:
            observe["middle_bones"] = bone_rows(rig,BODY.segments)
            observe["middle_seconds"] = sample["seconds"]
    except Exception:
        RUN["error"] = traceback.format_exc()


def screenshot(force=False):
    if KIND!="corrected":
        return
    now = monotonic()
    if not force and now-RUN["screenshot_time"]<.105:
        return
    label = f"frame-{len(RUN['frames']):05d}.png"
    bpy.ops.screen.screenshot(filepath=str(OUTPUT/label))
    observed = RUN.get("observe")
    RUN["frames"].append({"file":label,"seconds":now-START,"case":CASES[RUN["index"]].key,
                          "phase":stage_read()[0],
                          "projected_p99_px":observed["samples"][-1]["projected_p99_px"]
                          if observed and observed["samples"] else 0.})
    RUN["screenshot_time"] = now


def begin_case(window,area,region):
    action = lambda name: bpy.ops.ues1.control(action=name)
    assert action("reset")=={"FINISHED"}
    state = bpy.context.scene.ues1
    state.mode = "TARGETS"
    state.first = "joint.left_hand"
    state.review_case = CASES[RUN["index"]].key
    state.both = False
    state.slow = True
    view = area.spaces.active.region_3d
    view.view_perspective = "ORTHO"
    view.view_rotation = Quaternion((1,0,0),radians(90))
    view.view_location = Vector((0.,0.,.99))
    view.view_distance = 2.8
    graph = bpy.context.evaluated_depsgraph_get()
    meshes = tuple(ob for ob in bpy.context.scene.objects if ob.type=="MESH" and not ob.name.startswith("BP8 ")
                   and ob.visible_get(view_layer=bpy.context.view_layer,viewport=area.spaces.active)
                   and len(ob.data.vertices))
    assert meshes,"No visible character meshes"
    RUN["observe"] = dict(started=monotonic(),mesh_objects=meshes,bind_mesh=mesh_rows(graph,meshes),
                          start_bones=bone_rows(lab.rig().evaluated_get(graph),BODY.segments),
                          peak_bones=None,middle_bones=None,peak_px=-1.,samples=[],draw_count=0,
                          draw_revisions=set(),last_sample=0.)
    RUN["phase"] = "ready"
    RUN["deadline"] = monotonic() + .38


def finish_case():
    guide = lab.guide()
    current = RUN["observe"]
    key = guide.case.key
    assert guide.status=="complete",(key,guide.message)
    samples = current["samples"]
    assert len(samples)>=5,(key,len(samples))
    graph = bpy.context.evaluated_depsgraph_get()
    end_bones = bone_rows(lab.rig().evaluated_get(graph),BODY.segments)
    summary = {"sample_count":len(samples),"draw_frames":current["draw_count"],
               "drawn_pose_revisions":len(current["draw_revisions"]),
               "max_world_mm":max(row["world_max_mm"] for row in samples),
               "max_p99_projected_px":max(row["projected_p99_px"] for row in samples),
               "max_projected_px":max(row["projected_max_px"] for row in samples),
               "end_world_mm":samples[-1]["world_max_mm"],"end_projected_px":samples[-1]["projected_max_px"],
               "peak_seconds":current["peak_seconds"],"mid_seconds":current.get("middle_seconds"),
               "start_matrices_armature_space":current["start_bones"],
               "middle_matrices_armature_space":current["middle_bones"],
               "peak_matrices_armature_space":current["peak_bones"],"final_matrices_armature_space":end_bones,
               "events":guide.events,"samples":samples}
    summary["different_mesh_samples"] = sum(abs(a["world_max_mm"]-b["world_max_mm"])>.15
                                             for a,b in zip(samples,samples[1:]))
    RUN["cases"][key] = summary
    if KIND=="corrected" and key=="reset":
        frames = [frame for frame in RUN["frames"] if frame["case"]=="reset"]
        RUN["stills"].update(first=frames[0]["file"],peak=max(frames,key=lambda f:f["projected_p99_px"])["file"],
                             final=frames[-1]["file"])
    print("BLENDER_VISIBLE",key,summary["max_world_mm"],summary["max_p99_projected_px"],
          summary["drawn_pose_revisions"],flush=True)
    RUN["observe"] = None


def done(error=None):
    if DRAW is not None:
        bpy.types.SpaceView3D.draw_handler_remove(DRAW,"WINDOW")
    atomic_json(OUTPUT/"capture.json",{"native":not bpy.app.background,"kind":KIND,
        "scratch":str(lab.session_file.parent),"error":error,"cases":RUN["cases"],"frames":RUN["frames"],
        "stills":RUN["stills"],"units":{"world_displacement":"mm","projection":"viewport pixels"},
        "mesh_projection_scope":"same-index evaluated vertices whose endpoints project inside the camera viewport; no occlusion test"})
    print("VISUAL_DONE",error,flush=True)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.25)
    return None


def run():
    global DRAW
    try:
        if RUN.get("error"):
            raise RuntimeError(RUN["error"])
        if monotonic()-START>130:
            raise TimeoutError(f"Visible playback timed out in {RUN['phase']}")
        window = bpy.context.window_manager.windows[0]
        area = next(a for a in window.screen.areas if a.type=="VIEW_3D")
        sidebar = next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince":
            return .20
        view = next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=window,area=area,region=view):
            phase = RUN["phase"]
            if phase=="enter":
                bpy.context.preferences.view.show_splash = False
                for value in ("PRESS","RELEASE"):
                    window.event_simulate("ESC",value,x=view.x+50,y=view.y+50)
                assert bpy.ops.ues1.control(action="enter")=={"FINISHED"}
                RUN["area"] = area
                DRAW = bpy.types.SpaceView3D.draw_handler_add(draw,(),"WINDOW","POST_PIXEL")
                RUN["phase"] = "begin"
            elif phase=="begin":
                begin_case(window,area,view)
            elif phase=="ready":
                screenshot()
                if monotonic()>=RUN["deadline"]:
                    assert bpy.ops.ues1.control(action="case")=={"FINISHED"}
                    RUN["phase"] = "running"
            elif phase=="running":
                screenshot()
                if lab.guide().status!="running":
                    RUN["phase"] = "hold"
                    RUN["deadline"] = monotonic() + .72
            elif phase=="hold":
                screenshot()
                if monotonic()>=RUN["deadline"]:
                    finish_case()
                    RUN["index"] += 1
                    if RUN["index"]==len(CASES):
                        return done()
                    RUN["phase"] = "begin"
    except Exception:
        return done(traceback.format_exc())
    return .085


bpy.app.timers.register(run,first_interval=1.45)
