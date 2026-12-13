"""Exercise the actual Blender Movement Lab after the asset and launcher reopen."""
import hashlib
import json
from pathlib import Path
import sys
import traceback

import bpy

HERE=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(HERE.parent/"movement_lab"))
import black_prince_movement_lab as lab
from black_prince_movement_lab import collision_lab as ui

assert not bpy.app.background
scratch=HERE/"native_owner_smoke"
scratch.mkdir(exist_ok=True)
lab.verification_root=lambda scene:scratch
checks={}
asset=Path(bpy.data.filepath)
def sha():
    with asset.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()
initial=sha()
attempts=0


def require(name,result):
    checks[name]=bool(result)
    if not result:
        raise AssertionError(name)


def area():
    w=bpy.context.window_manager.windows[0]
    a=next(a for a in w.screen.areas if a.type=="VIEW_3D")
    return w,a,next(r for r in a.regions if r.type=="WINDOW")


def operator(command):
    w,a,r=area()
    with bpy.context.temp_override(window=w,area=a,region=r):
        return bpy.ops.bp8.contact(command=command)


def finish(error=None):
    result={"checks":checks,"error":error,"native":True,"blender":bpy.app.version_string,"asset_unchanged":initial==sha()}
    (HERE/"native_anatomy.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print("R1_NATIVE",json.dumps(result),flush=True)
    bpy.app.timers.register(exit_app,first_interval=.3)


def exit_app():
    bpy.ops.wm.quit_blender()
    return None


def first():
    global attempts
    try:
        w,a,r=area()
        sidebar=next(r for r in a.regions if r.type=="UI")
        attempts+=1
        if sidebar.active_panel_category!="Black Prince" and attempts<28:
            return .25
        sc=bpy.context.scene
        state=sc.contact_state
        require("launcher sidebar",lab.usable(sc) and sidebar.active_panel_category=="Black Prince")
        state.side="L"
        state.preset="across"
        require("opposite chest operator",operator("preset")=={"FINISHED"})
        ctrl,route=ui.LIVE[sc.as_pointer()]
        require("resolved contralateral landmark",ctrl.last_targets["L"].location.x<-.05 and "R" not in ctrl.last_targets)
        require("checked trajectory and actual end feedback",len(route.poses)>1 and bool(ctrl.last_anatomy))
        state.visualize=True
        require("overlay enabled",a.spaces.active.overlay.show_overlays and bpy.data.collections.get(ui.COLLECTION))
        for view in ui.VIEWS:
            require("camera "+view,operator("view:"+view)=={"FINISHED"})
        w,a,r=area()
        with bpy.context.temp_override(window=w,area=a,region=r):
            bpy.ops.screen.screenshot(filepath=str(HERE/"native_anatomy.png"))
        state.verdict="PASS"; state.note="Automated native operator check only"
        require("owner note saved separately",operator("record")=={"FINISHED"})
        verdict=json.loads((scratch/"anatomical_manual.json").read_text(encoding="utf-8"))
        require("verified asset-bound note",verdict["lab"]==initial and verdict["results"]["across:L"]["verdict"]=="PASS")
        require("neutral reset",operator("reset")=={"FINISHED"} and sc.frame_current==1 and sc.as_pointer() not in ui.LIVE)
        state.visualize=False
        state.side="R"; state.preset="skirt"
        state.offset_height=-.004
        state.offset_angle=4.
        state.custom_orientation=True
        state.palm_direction=(-.56,.77,-.31)
        state.finger_direction=(.04,.19,-1.)
        state.finger_curl=.02
        require("custom orientation and surface command",operator("preset")=={"FINISHED"})
        ctrl,route=ui.LIVE[sc.as_pointer()]
        target=ctrl.last_targets["R"]
        require("resolved overrides",abs(target.curl-.02)<.001 and target.palm.x>.45 and target.finger.z<-.8)
        operator("reset")
        state.custom_orientation=False
        state.side="B"; state.preset="rest"; state.speed=.25
        require("original rest sweep",operator("sweep")=={"FINISHED"} and sc.as_pointer() in ui.PLAY)
        bpy.app.timers.register(second,first_interval=.30)
    except Exception:
        finish(traceback.format_exc())
    return None


def second():
    try:
        sc=bpy.context.scene
        require("pause on live sweep",operator("pause")=={"FINISHED"} and ui.PLAY[sc.as_pointer()][2] is not None)
        require("resume",operator("pause")=={"FINISHED"} and ui.PLAY[sc.as_pointer()][2] is None)
        operator("reset")
        sc.bp8_state.upper_lab_mode="DISTAL"
        sc.distal_state.L_elbow=55.
        require("B mode still operates",abs(lab.distal_lab.LAST[sc.as_pointer()]["feedback"]["sides"]["L"]
                                             ["elbow_measured_deg"]-55.)<.01)
        sc.bp8_state.upper_lab_mode="BP8"
        w,a,r=area()
        with bpy.context.temp_override(window=w,area=a,region=r):
            require("BP8 mode selectable",bpy.ops.bp8.command(command="load")=={"FINISHED"})
        finish()
    except Exception:
        finish(traceback.format_exc())
    return None


bpy.app.timers.register(first,first_interval=1.35)

