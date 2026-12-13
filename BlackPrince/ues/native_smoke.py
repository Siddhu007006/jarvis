"""Run scheduled checks in a native, visible Blender session."""
import json
from pathlib import Path
import sys
import traceback

import bpy

from BlackPrince.ues.publication import LAB, SOURCES, STAGE, atomic_json, pinned_sources, sha
import black_prince_movement_lab as legacy
from ues0_live_preview import active, body, motor, review_path, session_file

CHECKS = {}
ATTEMPTS = 0


def check(label,value):
    CHECKS[label] = bool(value)
    if not value:
        raise AssertionError(label)


def quit_preview():
    bpy.ops.wm.quit_blender()
    return None


def run():
    global ATTEMPTS
    ATTEMPTS += 1
    try:
        w = bpy.context.window_manager.windows[0]
        area = next(a for a in w.screen.areas if a.type=="VIEW_3D")
        sidebar = next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince" and ATTEMPTS<24:
            return .25
        view = next(r for r in area.regions if r.type=="WINDOW")
        sc = bpy.context.scene
        source_hashes = pinned_sources()
        check("Native Black Prince sidebar",not bpy.app.background and sidebar.active_panel_category=="Black Prince")
        check("Disposable copy and verified source",session_file!=SOURCES[LAB] and sha(session_file)==source_hashes[LAB])
        check("Blender recovery files confined to scratch",Path(bpy.app.tempdir).is_relative_to(session_file.parent))
        rig = bpy.data.objects["Armature"]
        state = sc.ues0
        with bpy.context.temp_override(window=w,area=area,region=view):
            check("Enter exclusive preview",bpy.ops.ues0.preview(operation="enter")=={"FINISHED"} and active())
            check("Legacy outputs cannot run while UES owns pose",not bpy.ops.bp8.command.poll())
            for region,key in (("neck_head","joint.head"),("leg","joint.left_upper_leg"),("hand","joint.right_index_proximal")):
                state.region, state.joint = region,key
                state.degrees=7.
                check("Apply "+key,bpy.ops.ues0.preview(operation="apply")=={"FINISHED"})
                observed=rig.pose.bones[body.segments[key].bone].rotation_quaternion
                check("Live state matches "+key,abs(observed.x-motor.state.joints[key].orientation_xyzw[0])<1e-6)
            state.region="hair"
            state.joint=next(k for k,v in body.segments.items() if v.region=="hair")
            check("Unsupported hair has no preview actuator",state.joint not in body.preview)
            check("Focus another region",bpy.ops.ues0.preview(operation="focus")=={"FINISHED"})
            state.region="neck_head"
            state.joint="joint.head"
            state.verdict="NOT TESTED"
            state.note="Automated native smoke, not owner approval"
            check("Owner report outside scratch",bpy.ops.ues0.preview(operation="record")=={"FINISHED"} and review_path.is_file())
            result=json.loads(review_path.read_text(encoding="utf-8"))
            check("Owner report bound to Master",result["source_master"]==source_hashes["BlackPrince_Master.blend"])
            check("Bind reset",bpy.ops.ues0.preview(operation="reset")=={"FINISHED"} and
                  motor.state.joints["joint.head"].orientation_xyzw==(0.,0.,0.,1.))
            check("BP8 restored when UES releases",bpy.ops.ues0.preview(operation="leave")=={"FINISHED"} and not active()
                  and bpy.ops.bp8.command(command="load")=={"FINISHED"})
            bpy.ops.ues0.preview(operation="enter")
            state.degrees=8.
            bpy.ops.ues0.preview(operation="apply")
            bpy.ops.screen.screenshot(filepath=str(STAGE/"verification/native_ues0.png"))
            bpy.ops.wm.save_as_mainfile(filepath=str(session_file),check_existing=False)
        check("Native Save only changed preview file",sha(session_file)!=source_hashes[LAB] and pinned_sources()==source_hashes)
        error = None
    except Exception:
        error = traceback.format_exc()
    atomic_json(STAGE/"verification/native_ues0.json",{"checks":CHECKS,"error":error,"native":not bpy.app.background,
                                                        "scratch":str(session_file.parent)})
    print("UES0_NATIVE",CHECKS,error,flush=True)
    bpy.app.timers.register(quit_preview,first_interval=.25)
    return None


bpy.app.timers.register(run,first_interval=1.5)

