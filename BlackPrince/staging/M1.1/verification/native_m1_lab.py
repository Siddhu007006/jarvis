"""Drive the actual released M1.1 add-on inside a real Blender window."""
import json
import shutil
import sys
import traceback
from pathlib import Path

import bpy

root = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0,str(root/"movement_lab"/"BlackPrince_MovementLab.zip"))
import black_prince_movement_lab as lab
from black_prince_movement_lab import motor_lab
from black_prince_movement_lab.shoulder import NAME

reports = root/"verification"/"native_smoke_owner"
reports.mkdir(exist_ok=True)
for file in ("readiness_matrix.json","automated_qualification.json","manual_verification.json","m1_1_readiness.json"):
    shutil.copyfile(root/"verification"/"owner"/file,reports/file)
lab.verification_root=lambda _scene:reports
lab.register()
checks = {}


def require(label,test):
    checks[label]=bool(test)
    if not test:
        raise AssertionError(label)


def drive(window,area,region):
    scene = bpy.context.scene
    region_ui = next(r for r in area.regions if r.type=="UI")
    area.spaces.active.show_region_ui=True
    region_ui.active_panel_category="Black Prince"
    require("native_lab_panel",region_ui.active_panel_category=="Black Prince" and lab.usable(scene))
    state = scene.bp8_state
    motor = scene.m1_state
    require("body_region",state.body_region=="upper_limbs")
    require("generated_review_visible_by_default",state.review_view=="MOTOR")
    with bpy.context.temp_override(window=window,area=area,region=region):
        require("baseline_playback",bpy.ops.bp8.command(command="peak")=={"FINISHED"} and not state.manual)
        motor.case="shoulder.L.flex.160"
        require("live_shoulder_preset",bpy.ops.bp8.motor_request(operation="preset")=={"FINISHED"} and state.manual)
        result=motor_lab.FEEDBACK[scene.as_pointer()]["feedback"]
        require("live_shoulder_correction",result["corrective_mm"]["L"]>2.)
        key=bpy.data.objects["body"].data.shape_keys.key_blocks[NAME]
        require("interactive_residual",key.value==1.)
        require("reset_controls",bpy.ops.bp8.command(command="neutral")=={"FINISHED"})
        state.L_abd=150
        require("slider_path",motor_lab.FEEDBACK[scene.as_pointer()]["feedback"]["joint_values"]["L"]["abd"]>=100)
        motor.case="grip.R.sphere.0.022"
        require("adaptive_object_preset",bpy.ops.bp8.motor_request(operation="preset")=={"FINISHED"})
        result=motor_lab.FEEDBACK[scene.as_pointer()]["feedback"]
        require("object_and_contact_feedback",bpy.data.objects.get(motor_lab.OBJECT) and "R:grip" in result["contacts"])
        state.hand_camera="R"
        require("hand_camera",bpy.ops.bp8.command(command="view:Hand close-up")=={"FINISHED"})
        motor.verdict="FAIL"
        motor.note="Isolated UI smoke"
        require("save_isolated_owner_record",bpy.ops.bp8.motor_request(operation="save")=={"FINISHED"})
        manual=json.loads((reports/"manual_m1_1.json").read_text(encoding="utf-8"))
        require("exact_case_and_binding_saved",manual["results"][motor.case]["observation"]=="Isolated UI smoke"
                and manual["master"]==lab.binding(scene)["master"])
        matrix=json.loads((reports/"m1_1_readiness.json").read_text(encoding="utf-8"))
        require("independent_combined_verdict",matrix[motor.case]["owner"]=="FAIL" and not matrix[motor.case]["qualified"])
        bpy.ops.screen.screenshot(filepath=str(root/"verification"/"native_m1_lab.png"))
        require("return_to_reference_disables_residual",bpy.ops.bp8.command(command="load")=={"FINISHED"} and key.value==0.)
        require("grip_fixture_hidden",bpy.data.objects[motor_lab.OBJECT].hide_get())


def start():
    try:
        window=bpy.context.window_manager.windows[0]
        area=next(a for a in window.screen.areas if a.type=="VIEW_3D")
        region=next(r for r in area.regions if r.type=="WINDOW")
        require("native_window",not bpy.app.background)
        drive(window,area,region)
        success,error=True,""
    except Exception:
        success,error=False,traceback.format_exc()
    report={"success":success,"checks":checks,"error":error,"native":not bpy.app.background}
    (root/"verification"/"native_m1_lab.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print("M1_NATIVE",json.dumps(report),flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.4)
    return None


bpy.app.timers.register(start,first_interval=1.5)
