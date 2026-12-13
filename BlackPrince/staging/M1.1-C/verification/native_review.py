"""Drive the production sidebar operators in a visible Blender event loop."""
import hashlib
import json
import sys
import traceback
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0,str(HERE.parent/"movement_lab"))
import black_prince_movement_lab as lab
from black_prince_movement_lab import collision_lab as ui

assert not bpy.app.background
asset = Path(bpy.data.filepath)
digest = lambda: hashlib.file_digest(asset.open("rb"),"sha256").hexdigest()
start = digest()
scratch = HERE/"native_owner_smoke"
scratch.mkdir(exist_ok=True)
lab.verification_root = lambda _scene: scratch
sc = bpy.context.scene
checks = {}
launch_retries = 0


def record(name,value):
    checks[name] = bool(value)
    if not value:
        raise AssertionError(name)


def area():
    w = bpy.context.window_manager.windows[0]
    a = next(a for a in w.screen.areas if a.type=="VIEW_3D")
    return w,a,next(r for r in a.regions if r.type=="WINDOW")


def run(cmd):
    w,a,r = area()
    with bpy.context.temp_override(window=w,area=a,region=r):
        return bpy.ops.bp8.contact(command=cmd)


def feedback():
    return ui.LIVE[sc.as_pointer()][1]


def finish(error=None):
    summary = {"native":True,"blender":bpy.app.version_string,"checks":checks,"error":error,
               "unchanged_after_open":digest()==start,"pass":not error and all(checks.values())}
    (HERE/"native_contact.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print("M1C_NATIVE",json.dumps(summary),flush=True)
    def end():
        bpy.ops.wm.quit_blender()
        return None
    bpy.app.timers.register(end,first_interval=.3)


def after():
    try:
        state=sc.contact_state
        record("sweep advanced",ui.LIVE[sc.as_pointer()][0].current!=ui.LIVE[sc.as_pointer()][0].seed)
        record("pause",run("pause")=={"FINISHED"} and ui.PLAY[sc.as_pointer()][2] is not None)
        record("resume",run("pause")=={"FINISHED"} and ui.PLAY[sc.as_pointer()][2] is None)
        state.preset="hips"
        record("bilateral near garment",run("preset")=={"FINISHED"} and len(feedback().contacts)==2)
        for view in ui.VIEWS:
            record("view "+view,run("view:"+view)=={"FINISHED"})
        state.verdict="PASS"
        state.note="Automated native UI smoke only"
        record("owner result writes", run("record")=={"FINISHED"})
        owner=json.loads((scratch/"contact_manual.json").read_text(encoding="utf-8"))
        record("owner note and asset binding",owner["lab"]==start and owner["results"]["hips:B"]["verdict"]=="PASS")
        w,a,r = area()
        with bpy.context.temp_override(window=w,area=a,region=r):
            bpy.ops.screen.screenshot(filepath=str(HERE/"native_contact.png"))
        record("neutral restored",run("reset")=={"FINISHED"} and sc.frame_current==1 and
               sc.as_pointer() not in ui.LIVE and not bpy.data.collections.get(ui.COLLECTION) and
               bpy.data.objects["Armature"].animation_data.action.name=="BP7 Upper Limb Motion")
        sc.bp8_state.upper_lab_mode="DISTAL"
        sc.distal_state.L_elbow=55.
        record("B elbow controls still respond",abs(lab.distal_lab.LAST[sc.as_pointer()]["feedback"]["sides"]["L"]
                                                     ["elbow_measured_deg"]-55)<.01)
        sc.bp8_state.upper_lab_mode="BP8"
        with bpy.context.temp_override(window=w,area=a,region=r):
            record("BP8 still selectable",bpy.ops.bp8.command(command="load")=={"FINISHED"})
        finish()
    except Exception:
        finish(traceback.format_exc())
    return None


def first():
    global launch_retries
    try:
        w,a,r=area()
        sidepanel=next(r for r in a.regions if r.type=="UI")
        launch_retries += 1
        if launch_retries<28 and sidepanel.active_panel_category!="Black Prince":
            return .25
        record("actual launcher displays sidebar",lab.usable(sc) and sidepanel.active_panel_category=="Black Prince")
        record("contact default",sc.bp8_state.upper_lab_mode=="CONTACT")
        state=sc.contact_state
        state.visualize=True
        record("overlay", bpy.data.collections.get(ui.COLLECTION) is not None and a.spaces.active.overlay.show_overlays)
        state.side="L"
        state.preset="skirt_probe"
        record("blocked dangerous target",run("preset")=={"FINISHED"} and feedback().status=="LIMITED")
        state.handling=False
        record("comparison reports penetration",run("preset")=={"FINISHED"} and feedback().status=="COMPARISON PENETRATION")
        state.handling=True
        state.side="R"
        target=bpy.data.objects["Contact target R"]
        target.location=(-.30,-.18,1.23)
        record("draggable target accepted",run("markers")=={"FINISHED"} and feedback().status=="REACHED" and
               abs(state.R_target[1]+.18)<.001 and set(feedback().errors_mm)=={"R"})
        state.handling=False
        state.handling=True
        record("changing modes cancels previous sweep",sc.as_pointer() not in ui.PLAY)
        state.speed=.25
        state.side="B"
        state.preset="rear"
        record("bilateral sweep queued",run("sweep")=={"FINISHED"} and sc.as_pointer() in ui.PLAY)
        bpy.app.timers.register(after,first_interval=.4)
    except Exception:
        finish(traceback.format_exc())
    return None


bpy.app.timers.register(first,first_interval=1.6)

