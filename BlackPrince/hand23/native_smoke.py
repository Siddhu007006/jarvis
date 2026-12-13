"""Drive the hand review through the visible Blender timer and real object display."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

from BlackPrince.hand23.publication import EVIDENCE,PUBLISHED
from BlackPrince.hand23.surface import SHAPE
from BlackPrince.ues.publication import LAB,atomic_json,pinned_sources,read,sha
from BlackPrince.ues2.blender_surface import coordinates
import ues23_live_lab as lab

START=monotonic()
TESTS=("wrist","palm","finger","index","little","object","combined")
STATE={"phase":"enter","i":0}
RESULTS={}
GUIDES={}


def check(label,value):
    RESULTS[label]=bool(value)
    print("UES23_NATIVE",label,bool(value),flush=True)
    if not value:
        raise AssertionError(label)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":RESULTS,
      "guides":GUIDES,"error":error,"scratch":str(lab.session_file.parent),
      "publication_sha256":sha(PUBLISHED),"run_id":os.environ["BLACKPRINCE_UES23_RUN"]})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def run():
    try:
        if monotonic()-START>153.:
            raise TimeoutError(STATE["phase"])
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        if next(r for r in area.regions if r.type=="UI").active_panel_category!="Black Prince":
            return .2
        region=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=win,area=area,region=region):
            action=lambda code:bpy.ops.ues23.lab(action=code)
            scene=bpy.context.scene
            settings=scene.ues23
            skin=bpy.data.objects["body"]
            cloth=bpy.data.objects["cloth1"]
            session=lab.current()
            if STATE["phase"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for val in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",val,x=region.x+48,y=region.y+48)
                check("Source pinned after independent reopen",sha(lab.session_file)==pinned_sources()[LAB])
                check("Enter hand review",action("enter")=={"FINISHED"} and lab.current())
                check("One movement authority",not bpy.ops.ues22.lab.poll() and
                      not bpy.ops.ues21.lab.poll() and not bpy.ops.ues1.control.poll() and not bpy.ops.bp8.command.poll())
                check("Skin and dressed modes",action("skin")=={"FINISHED"} and cloth.hide_get() and
                      action("dressed")=={"FINISHED"} and not cloth.hide_get())
                check("Close-up views",all(action(v)=={"FINISHED"} for v in ("palmar","dorsal","radial","quarter")))
                settings.verdict="PASS"
                check("Unobserved PASS refused",action("record")=={"CANCELLED"})
                settings.verdict="NOT TESTED"
                STATE.update(phase="start",bind=coordinates(skin))
            elif STATE["phase"]=="start":
                case=TESTS[STATE["i"]]
                settings.case,settings.speed=case,.50
                settings.side="both" if case=="combined" else "right" if case=="little" else "left"
                check("Start "+case,action("review")=={"FINISHED"})
                STATE.update(phase="active",origin=coordinates(skin),peak=0.,revs=set(),hold=None)
            elif STATE["phase"]=="active":
                case=TESTS[STATE["i"]]
                rev=session.motor.state.revision
                STATE["revs"].add(rev)
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(coordinates(skin)-STATE["origin"],axis=1).max()))
                if case=="wrist" and STATE["hold"] is None and len(STATE["revs"])>4:
                    check("Pause",action("pause")=={"FINISHED"} and session.paused)
                    STATE["hold"]=rev
                    return .34
                if case=="wrist" and type(STATE["hold"]) is int:
                    check("Pose held during pause",rev==STATE["hold"])
                    check("Resume",action("pause")=={"FINISHED"} and not session.paused)
                    STATE["hold"]="resumed"
                if not session.complete:
                    return .12
                check("Visible geometry changes "+case,STATE["peak"]>.005 and len(STATE["revs"])>=6)
                trace=session.complete["segments"]
                check("Terminal segments "+case,trace and all(x["motor"]["status"]=="reached" for x in trace))
                GUIDES[case]={"revisions":len(STATE["revs"]),"mesh_peak_m":STATE["peak"],"segments":len(trace),
                              "contact":trace[-1]["contact"]}
                if case=="palm":
                    current=coordinates(skin)
                    pose=session.motor.state
                    check("Same-bone shape comparison",action("compare")=={"FINISHED"} and
                          session.surface.shape.mute and pose==session.motor.state and
                          np.max(abs(coordinates(skin)-current))>.0003 and action("compare")=={"FINISHED"})
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-palm.png"))
                if case=="object":
                    check("Object fixture and independent feedback",bool(session.objects) and bool(trace[-1]["contact"]))
                    check("Fixture drawn in viewport",session.fixture_draws>0)
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-object.png"))
                if case=="combined":
                    check("Atomic 24 carrier sample",len(trace[-1]["motor"]["residuals"])==24)
                settings.note="Automated native workflow check, owner visual review pending."
                check("Save case trace "+case,action("record")=={"FINISHED"} and
                      read(lab.report)["observations"][-1]["trace"]["case"]==case)
                STATE["i"]+=1
                STATE["phase"]="start" if STATE["i"]<len(TESTS) else "cancel"
            elif STATE["phase"]=="cancel":
                settings.case="finger"
                check("Start cancellable segment",action("review")=={"FINISHED"})
                STATE["phase"]="cancelling"
            elif STATE["phase"]=="cancelling":
                if not session.motor.active:
                    return .12
                check("Cancel requests bounded segment stop",action("cancel")=={"FINISHED"} and
                      not session.queue and session.motor.feedback.status=="cancelling")
                STATE["phase"]="finish"
            elif STATE["phase"]=="finish":
                if session.motor.active:
                    return .12
                check("Cancelled state reached",session.motor.feedback.status=="cancelled")
                check("Reset restores skin and removes fixtures",action("reset")=={"FINISHED"} and
                      np.max(abs(coordinates(skin)-STATE["bind"]))<2e-7 and not session.objects)
                settings.verdict="PASS"
                check("Reset invalidates earlier proof",action("record")=={"CANCELLED"})
                check("Restore old Lab and remove scratch shape",action("leave")=={"FINISHED"} and
                      bpy.ops.ues22.lab.poll() and bpy.ops.ues21.lab.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(SHAPE) is None)
                check("Scratch binary unchanged",sha(lab.session_file)==pinned_sources()[LAB])
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .12


bpy.app.timers.register(run,first_interval=1.4)
