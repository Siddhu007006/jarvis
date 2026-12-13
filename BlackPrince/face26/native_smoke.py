"""Exercise the real Blender Facial Lab and isolated verdict persistence."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues26_live as live
from BlackPrince.face26.lab import CASES
from BlackPrince.face26.publication import EVIDENCE, PUBLISHED
from BlackPrince.face26.surface import KEY
from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, read, sha
from BlackPrince.ues2.blender_surface import coordinates

START=monotonic()
CHECKS,PROOF={},{}
STATE={"step":"enter","i":0}


def check(name,result):
    CHECKS[name]=bool(result)
    print("UES26_NATIVE",name,bool(result),flush=True)
    if not result:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,"cases":PROOF,
       "error":error,"run_id":os.environ["BLACKPRINCE_UES26_RUN"],"scratch":str(live.session_file.parent),
       "publication_sha256":sha(PUBLISHED),"automated_verdict_file":live.report.name})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def run():
    try:
        if monotonic()-START>155:
            raise TimeoutError((STATE["step"],STATE["i"],live.current().status if live.current() else None))
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        ui=next(r for r in area.regions if r.type=="UI")
        if ui.active_panel_category!="Black Prince":
            return .2
        region=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=win,area=area,region=region):
            command=lambda x:bpy.ops.ues26.lab(action=x)
            settings=bpy.context.scene.ues26
            skin=bpy.data.objects["body"]
            review=live.current()
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for v in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",v,x=region.x+40,y=region.y+40)
                check("Disposable Lab hash and independent reopen",sha(live.session_file)==pinned_sources()[LAB])
                check("Open facial review",command("enter")=={"FINISHED"} and live.current())
                check("Other modes cannot write",not bpy.ops.ues25.lab.poll() and not bpy.ops.ues24.lab.poll()
                      and not bpy.ops.ues23r1.lab.poll() and not bpy.ops.bp8.command.poll())
                check("Three close-up views",all(command(k)=={"FINISHED"} for k in ("quarter","side","front")))
                hair=bpy.data.objects["hair"]
                check("Optional brow inspection",command("hair")=={"FINISHED"} and hair.hide_get()
                      and command("hair")=={"FINISHED"} and not hair.hide_get())
                settings.verdict="PASS"
                check("Reject unobserved PASS",command("record")=={"CANCELLED"} and not live.report.exists())
                STATE.update(step="start",neutral=coordinates(skin))
            elif STATE["step"]=="start":
                case=CASES[STATE["i"]][0]
                settings.case,settings.speed=case,.50
                check("Start "+case,command("review")=={"FINISHED"})
                STATE.update(step="motion",peak=0.,local_peak=0.,updates=review.updates,revisions=set())
            elif STATE["step"]=="motion":
                case=CASES[STATE["i"]][0]
                STATE["revisions"].add(review.motor.state.revision)
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(
                    coordinates(skin)-STATE["neutral"],axis=1).max()))
                STATE["local_peak"]=max(STATE["local_peak"],review.surface.applied_max_mm)
                if review.proof is None:
                    if not review.motor.active and not review.queue and review.case is None:
                        raise AssertionError(review.status)
                    return .11
                check("Native deformation "+case,STATE["peak"]>.0008 and STATE["local_peak"]>.6
                      and len(STATE["revisions"])>=4 and review.updates-STATE["updates"]>=8)
                check("Reached "+case,all(x["motor"]["status"]=="reached" for x in review.proof["segments"]))
                PROOF[case]={"peak_evaluated_mesh_m":STATE["peak"],"local_face_peak_mm":STATE["local_peak"],
                             "updates":review.updates-STATE["updates"],"revisions":len(STATE["revisions"])}
                if case=="ocular":
                    old=review.motor.state
                    normal=coordinates(skin)
                    check("Same-pose correction toggle",command("compare")=={"FINISHED"}
                          and review.motor.state is old and np.max(np.abs(coordinates(skin)-normal))>1e-5
                          and command("compare")=={"FINISHED"})
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-viewport.png"))
                settings.verdict="PASS" if STATE["i"]%2==0 else "FAIL"
                settings.note="Automated Blender smoke only"
                check("Immediate verdict "+case,command("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                row=read(live.report)["observations"][-1]
                check("Saved trace "+case,row["trace"]["case"]==case and row["verdict"]==settings.verdict)
                STATE["i"]+=1
                STATE["step"]="start" if STATE["i"]<len(CASES) else "reset"
            elif STATE["step"]=="reset":
                check("Exact neutral restoration",command("reset")=={"FINISHED"}
                      and np.abs(coordinates(skin)-STATE["neutral"]).max()<2e-6)
                settings.side="left"
                settings.cheek_raise=.8
                check("Individual slider motion starts",command("apply")=={"FINISHED"})
                STATE["step"]="pause"
            elif STATE["step"]=="pause":
                check("Pause holds active move",review.motor.active and command("pause")=={"FINISHED"})
                STATE.update(step="resume",revision=review.motor.state.revision)
                return .28
            elif STATE["step"]=="resume":
                check("No native revision while paused",review.motor.state.revision==STATE["revision"])
                check("Resume slider motion",command("pause")=={"FINISHED"})
                STATE["step"]="end"
            elif STATE["step"]=="end":
                if review.motor.active:
                    return .11
                check("Independent slider honored",review.feedback["effective"]["left"]["cheek_raise"]>.79
                      and not any(review.feedback["effective"]["right"].values()))
                check("Close restores prior modes and removes scratch shape",command("leave")=={"FINISHED"}
                      and bpy.ops.ues25.lab.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(KEY) is None)
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .11


bpy.app.timers.register(run,first_interval=.30)
