"""Exercise the installed M1.1-B sidebar in a real Blender event loop."""
import hashlib
import json
import sys
import traceback
from pathlib import Path

import bpy

stage=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(stage/"movement_lab"/"BlackPrince_MovementLab.zip"))
import black_prince_movement_lab as lab
from black_prince_movement_lab import distal_lab
from black_prince_movement_lab.distal import KEY

scratch=stage/"verification"/"native_owner_smoke"
scratch.mkdir(exist_ok=True)
lab.verification_root=lambda _s:scratch
asset=Path(bpy.data.filepath)
start=hashlib.sha256(asset.read_bytes()).hexdigest()
lab.register()
lab._select_first(bpy.context.scene.bp8_state,bpy.context)
checks={}


def check(name,predicate):
    checks[name]=bool(predicate)
    if not checks[name]:
        raise AssertionError(name)


def area():
    w=bpy.context.window_manager.windows[0]
    a=next(a for a in w.screen.areas if a.type=="VIEW_3D")
    return w,a,next(r for r in a.regions if r.type=="WINDOW")


def run(command):
    w,a,r=area()
    with bpy.context.temp_override(window=w,area=a,region=r):
        return bpy.ops.bp8.distal(command=command)


def observed(scene):
    return distal_lab.LAST[scene.as_pointer()]["feedback"]


def finish(ok,err=""):
    result={"native":not bpy.app.background,"success":ok,"checks":checks,"error":err,
            "blender":bpy.app.version_string,"asset_saved_unchanged":hashlib.sha256(asset.read_bytes()).hexdigest()==start}
    (stage/"verification"/"native_distal.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print("M1B_NATIVE",json.dumps(result),flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.45)


def first():
    try:
        w,a,r=area()
        sc=bpy.context.scene
        state=sc.distal_state
        a.spaces.active.show_region_ui=True
        sidebar=next(r for r in a.regions if r.type=="UI")
        sidebar.active_panel_category="Black Prince"
        check("panel_visible",lab.usable(sc) and sidebar.active_panel_category=="Black Prince")
        check("distal_is_default",sc.bp8_state.upper_lab_mode=="DISTAL")
        state.L_elbow=94.
        state.R_elbow=42.
        state.L_twist=-49.
        state.R_twist=54.
        state.L_wrist=25.
        state.R_dev=16.
        data=observed(sc)["sides"]
        check("independent_elbows",abs(data["L"]["elbow_measured_deg"]-94)<.01 and abs(data["R"]["elbow_measured_deg"]-42)<.01)
        check("mirrored_pronation_axis",abs(data["L"]["pronation_measured_deg"]+49)<.01 and abs(data["R"]["pronation_measured_deg"]-54)<.01)
        check("separate_wrist_axes",abs(data["L"]["wrist_flex_measured_deg"]-25)<.01 and abs(data["R"]["wrist_dev_measured_deg"]-16)<.01)
        sh=bpy.data.objects["body"].data.shape_keys.key_blocks[KEY]
        check("live_distal_correction",sh.value==1 and max(observed(sc)["corrective_bind_delta_mm"].values())>1)
        state.before=True
        check("equal_bones_comparison",sh.value==0 and abs(observed(sc)["sides"]["L"]["elbow_measured_deg"]-94)<.01)
        state.before=False
        state.skin=True
        check("skin_isolation",bpy.data.objects["cloth1"].hide_get() and not bpy.data.objects["body"].hide_get())
        state.skin=False
        check("clothing_restored",not bpy.data.objects["cloth1"].hide_get())
        for name in ("Front","Rear","Side","3/4"):
            check("view_"+name,run("view:"+name)=={"FINISHED"})
        state.focus_side="L"
        check("capture_actual_target",run("capture_target")=={"FINISHED"})
        state.L_elbow=45.
        check("solve_reachable_target",run("target")=={"FINISHED"} and observed(sc)["status"]=="REACHED"
               and abs(observed(sc)["sides"]["L"]["elbow_measured_deg"]-94)<.03)
        state.target=(0,-3,1.5)
        check("reject_unreachable_target",run("target")=={"FINISHED"} and observed(sc)["status"]=="UNREACHABLE")
        state.case="twist_70"
        state.side="B"
        check("automatic_sweep_started",run("play")=={"FINISHED"})
        bpy.app.timers.register(second,first_interval=.55)
    except Exception:
        finish(False,traceback.format_exc())
    return None


def second():
    try:
        sc=bpy.context.scene
        state=sc.distal_state
        check("automatic_pose_changed",abs(observed(sc)["sides"]["L"]["pronation_measured_deg"])>4.)
        check("pause_sweep",run("pause")=={"FINISHED"} and sc.as_pointer() not in distal_lab.PLAYING)
        state.case="flex"
        state.side="R"
        check("inspect_selected_movement",run("pose")=={"FINISHED"} and abs(observed(sc)["sides"]["R"]["wrist_flex_measured_deg"]-68)<.02)
        state.focus_side="R"
        run("view:3/4")
        state.verdict="FAIL"
        state.note="Isolated native smoke only"
        check("save_owner_report",run("record")=={"FINISHED"})
        report=json.loads((scratch/"distal_manual.json").read_text(encoding="utf-8"))
        check("bound_report_content",report["lab"]==start and report["results"]["flex:R"]["verdict"]=="FAIL")
        w,a,r=area()
        with bpy.context.temp_override(window=w,area=a,region=r):
            bpy.ops.screen.screenshot(filepath=str(stage/"verification"/"native_distal.png"))
        check("reset_original_neutral",run("reset")=={"FINISHED"} and sc.frame_current==1 and
              bpy.data.objects["body"].data.shape_keys.key_blocks[KEY].value==0.)
        sc.bp8_state.upper_lab_mode="BP8"
        with bpy.context.temp_override(window=w,area=a,region=r):
            check("bp8_still_selectable",bpy.ops.bp8.command(command="load")=={"FINISHED"})
        finish(True)
    except Exception:
        finish(False,traceback.format_exc())
    return None


bpy.app.timers.register(first,first_interval=1.25)
