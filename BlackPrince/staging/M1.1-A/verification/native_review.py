"""Verify the shipped Shoulder A add-on in a real Blender window."""
import hashlib
import json
import sys
import time
import traceback
from pathlib import Path

import bpy

STAGE=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(STAGE/"movement_lab"/"BlackPrince_MovementLab.zip"))
import black_prince_movement_lab as lab
from black_prince_movement_lab import shoulder_lab
from black_prince_movement_lab.structural_shoulder import KEY,WELD

folder=STAGE/"verification"/"native_owner_smoke"
folder.mkdir(exist_ok=True)
lab.verification_root=lambda _scene:folder
start_hash=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()
lab.register()
lab._select_first(bpy.context.scene.bp8_state,bpy.context)
results={}


def check(name,value):
    results[name]=bool(value)
    if not value:
        raise AssertionError(name)


def panel():
    w=bpy.context.window_manager.windows[0]
    a=next(a for a in w.screen.areas if a.type=="VIEW_3D")
    r=next(r for r in a.regions if r.type=="WINDOW")
    return w,a,r


def cmd(name):
    w,a,r=panel()
    with bpy.context.temp_override(window=w,area=a,region=r):
        return bpy.ops.bp8.shoulder_a(command=name)


def finish(ok,error=""):
    path=STAGE/"verification"/"native_review.json"
    out={"checks":results,"success":ok,"error":error,"blender":bpy.app.version_string,
         "native":not bpy.app.background,"saved_asset_unchanged":hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()==start_hash}
    path.write_text(json.dumps(out,indent=2),encoding="utf-8")
    print("M1A_NATIVE",json.dumps(out),flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.4)


def first():
    try:
        scene=bpy.context.scene
        review=scene.m1a_state
        w,a,_=panel()
        a.spaces.active.show_region_ui=True
        ui=next(r for r in a.regions if r.type=="UI")
        ui.active_panel_category="Black Prince"
        check("native_panel",not bpy.app.background and lab.usable(scene) and ui.active_panel_category=="Black Prince")
        check("shoulder_mode_default",scene.bp8_state.review_view=="SHOULDER_A")
        review.L_elevation=170.
        check("left_slider_independent",abs(review.actual_l-170.)<.1 and abs(review.actual_r)<.1)
        check("lowered_side_no_corrective",review.maximum_r==0.)
        review.R_elevation=158.
        check("right_slider_independent",abs(review.actual_l-170.)<.1 and abs(review.actual_r-158.)<.1)
        m=shoulder_lab.adapter(bpy.context).motion
        check("live_structural_shape",review.maximum_l>1. and m.block[KEY].value==1.)
        check("local_weld_live",m.body.modifiers[WELD].show_viewport)
        review.before=True
        check("compare_same_angles",review.maximum_l<1e-4 and abs(review.actual_l-170.)<.1 and not m.body.modifiers[WELD].show_viewport)
        review.before=False
        review.skin=True
        check("skin_isolation",m.cloth.hide_get() and not m.body.hide_get())
        for v in ("Front","Rear","Side","Three-quarter"):
            check("view_"+v,cmd("view:"+v)=={"FINISHED"})
        review.case="B_forward"
        check("sweep_starts",cmd("play")=={"FINISHED"})
        bpy.app.timers.register(second,first_interval=.45)
    except Exception:
        finish(False,traceback.format_exc())
    return None


def second():
    try:
        w,a,r=panel()
        scene=bpy.context.scene
        review=scene.m1a_state
        check("sweep_advanced",3.<review.actual_l<65. and abs(review.actual_l-review.actual_r)<.1)
        check("sweep_paused",cmd("pause")=={"FINISHED"} and scene.as_pointer() not in shoulder_lab.PLAYING)
        check("peak_reaches_test_limit",cmd("peak")=={"FINISHED"} and abs(review.actual_l-175.)<.1)
        review.skin=False
        check("garment_restored",not bpy.data.objects["cloth1"].hide_get())
        review.close_side="B"
        cmd("view:Three-quarter")
        review.verdict="FAIL"
        review.note="Isolated native verification only"
        check("owner_report_saved",cmd("record")=={"FINISHED"})
        report=json.loads((folder/"shoulder_manual.json").read_text(encoding="utf-8"))
        check("owner_report_contents",report["lab"]==start_hash and report["results"]["B_forward"]["verdict"]=="FAIL")
        with bpy.context.temp_override(window=w,area=a,region=r):
            bpy.ops.screen.screenshot(filepath=str(STAGE/"verification"/"native_review.png"))
        check("approved_neutral_reset",cmd("reset")=={"FINISHED"} and scene.frame_current==1)
        check("neutral_dormant",bpy.data.objects["body"].data.shape_keys.key_blocks[KEY].value==0. and
              not bpy.data.objects["body"].modifiers[WELD].show_viewport)
        scene.bp8_state.review_view="LIBRARY"
        with bpy.context.temp_override(window=w,area=a,region=r):
            check("historical_library_load",bpy.ops.bp8.command(command="load")=={"FINISHED"})
        finish(True)
    except Exception:
        finish(False,traceback.format_exc())
    return None


bpy.app.timers.register(first,first_interval=1.25)
