"""Exercise the Movement Lab in a launched Blender window without writing the model."""
import hashlib
import json
import shutil
import sys
import time
import traceback
from pathlib import Path

import bpy

OUT=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
addon=OUT/"BlackPrince_MovementLab.zip"
sys.path.insert(0,str(addon if addon.is_file() else OUT))
import black_prince_movement_lab as lab

test_results=OUT/"native_smoke_workspace"
test_results.mkdir(exist_ok=True)
for entry in ("clips.json","automated_qualification.json"):
    shutil.copyfile(OUT/entry,test_results/entry)
lab.root=lambda scene:test_results
lab.register()
start_hash=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()
results={}
timetable={}


def require(name,predicate):
    results[name]=bool(predicate)
    if not predicate:
        raise AssertionError(name)


def area():
    window=bpy.context.window_manager.windows[0]
    view=next(a for a in window.screen.areas if a.type=="VIEW_3D")
    return window,view,next(r for r in view.regions if r.type=="WINDOW")


def command(action):
    w,a,r=area()
    with bpy.context.temp_override(window=w,area=a,region=r):
        return bpy.ops.bp8.command(command=action)


def finish(success,error=""):
    report={"success":success,"blender":bpy.app.version_string,"background":bpy.app.background,
            "loaded_addon":str(lab.__file__),
            "checks":results,"error":error,
            "model_file_unchanged":hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()==start_hash}
    (OUT/"movement_lab_native_smoke.json").write_text(json.dumps(report,indent=2))
    print("BP8_GUI_RESULT",json.dumps(report),flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.2)


def first():
    try:
        scene=bpy.context.scene
        state=scene.bp8_state
        w,a,r=area()
        require("native_window",not bpy.app.background and bool(w.screen))
        require("panel_registered",hasattr(bpy.types,"BP8_PT_movement_lab"))
        require("diagnostic_guard",lab.usable(scene))
        a.spaces.active.show_region_ui=True
        sidebar=next(region for region in a.regions if region.type=="UI")
        sidebar.active_panel_category="Black Prince"
        require("movement_lab_tab_drawn",sidebar.active_panel_category=="Black Prince")
        state.side="L"
        state.category="gestures"
        target=next(c for c in lab.manifest(scene)["catalog"] if c["title"]=="Victory" and c["side"]=="L")
        state.clip=target["id"]
        require("preset_select",command("load")=={"FINISHED"} and scene.frame_current==target["start"])
        require("preset_endpoint",command("peak")=={"FINISHED"} and scene.frame_current==target["peak"])
        require("frame_step",command("next")=={"FINISHED"} and scene.frame_current==target["peak"]+1)
        require("closeup_view",command("view:Hand close-up")=={"FINISHED"} and a.spaces.active.region_3d.view_distance<.4)
        for view in ("Front","Side","Rear","Three-quarter"):
            require("view_"+view,command("view:"+view)=={"FINISHED"})
        require("material_choice",command("shade:MATERIAL")=={"FINISHED"} and a.spaces.active.shading.type=="MATERIAL")
        require("solid_choice",command("shade:SOLID")=={"FINISHED"} and a.spaces.active.shading.type=="SOLID")
        for rate in (".25",".5","1","2"):
            state.speed=rate
            require("playback_speed_"+rate,state.speed==rate)
        state.loop=True
        command("restart")
        timetable["start"]=scene.frame_current
        bpy.app.timers.register(second,first_interval=.34)
    except Exception:
        finish(False,traceback.format_exc())
    return None


def second():
    try:
        scene=bpy.context.scene
        state=scene.bp8_state
        require("timer_playback_advance",scene.frame_current>timetable["start"])
        command("pause")
        require("pause_cleared_timer",scene.as_pointer() not in lab._RUNTIME)
        command("stop")
        require("stop_returned_clip_start",scene.frame_current==lab.active(state,scene)["start"])
        require("manual_enabled",command("manual")=={"FINISHED"} and state.manual)
        state.side="B"
        state.L_abd=134
        state.L_flex=35
        state.L_roll=28
        state.R_index1=49
        state.R_thumb1=23
        state.R_wrist=22
        m=lab.motion(bpy.context)
        require("independent_bilateral_controls",m.bones["index1_R"].rotation_quaternion.angle>.5 and
                m.bones["index1_L"].rotation_quaternion.angle<.01 and m.bones["hand_R"].rotation_quaternion.angle>.2)
        require("live_armhole_evaluation",any(abs(k.value)>1e-5 for k in m.corrective["L"]))
        state.verdict="FAIL"
        state.note="Native smoke test only. This file is separate from owner verification."
        require("annotation_write",command("save_verdict")=={"FINISHED"})
        recorded=json.loads(lab.report_path(scene).read_text())
        require("annotation_frame_and_configuration",next(iter(recorded["results"].values()))["joint_degrees"]["R"]["index1"]==49)
        matrix=json.loads((test_results/"readiness_matrix.json").read_text())
        chosen=next(row for row in matrix if row["id"]==lab.active(state,scene)["id"])
        require("separate_readiness_matrix_updated",len(matrix)==294 and chosen["owner"]=="FAIL" and not chosen["qualified"])
        state.note=""
        require("annotation_read",command("read_verdict")=={"FINISHED"} and "Native smoke" in state.note)
        require("neutral_reset",command("neutral")=={"FINISHED"} and m.bones["index1_R"].rotation_quaternion.angle<.01)
        command("load")
        require("return_to_preset",not state.manual and m.rig.animation_data.action.name==scene["bp8_master_action"])
        scene.frame_set(lab.active(state,scene)["peak"])
        w,a,r=area()
        with bpy.context.temp_override(window=w,area=a,region=r):
            if bpy.ops.screen.screenshot.poll():
                bpy.ops.screen.screenshot(filepath=str(OUT/"movement_lab_native.png"))
        finish(True)
    except Exception:
        finish(False,traceback.format_exc())
    return None


bpy.app.timers.register(first,first_interval=1.2)

