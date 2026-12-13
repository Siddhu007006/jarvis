"""Verify opened Blender viewport, evaluated motion and isolated verdict writes."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues25_live as live
from BlackPrince.eye25.lab import CASES
from BlackPrince.eye25.publication import EVIDENCE, PUBLISHED
from BlackPrince.eye25.surface import PREFIX
from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, read, sha
from BlackPrince.ues2.blender_surface import coordinates

START=monotonic()
CHECKS, CASE_PROOF={},{}
STATE={"step":"enter","i":0}


def check(name,result):
    CHECKS[name]=bool(result)
    print("UES25_NATIVE",name,bool(result),flush=True)
    if not result:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,
        "cases":CASE_PROOF,"error":error,"run_id":os.environ["BLACKPRINCE_UES25_RUN"],
        "scratch":str(live.session_file.parent),"publication_sha256":sha(PUBLISHED),
        "automated_verdict_file":live.report.name})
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
            command=lambda x:bpy.ops.ues25.lab(action=x)
            s=bpy.context.scene.ues25
            skin=bpy.data.objects["body"]
            review=live.current()
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for val in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",val,x=region.x+39,y=region.y+39)
                check("Pinned lab independently reopened",sha(live.session_file)==pinned_sources()[LAB])
                check("Native eye review opens",command("enter")=={"FINISHED"} and live.current())
                check("Only ocular review can write",not bpy.ops.ues24.lab.poll()
                      and not bpy.ops.ues23r1.lab.poll() and not bpy.ops.bp8.command.poll())
                check("Available close-up views",all(command(v)=={"FINISHED"} for v in ("quarter","side","front")))
                s.verdict="PASS"
                check("Blocks unseen PASS",command("record")=={"CANCELLED"} and not live.report.exists())
                STATE.update(step="start",neutral=coordinates(skin))
            elif STATE["step"]=="start":
                case=CASES[STATE["i"]][0]
                s.case,s.speed=case,.50
                check("Start "+case,command("review")=={"FINISHED"})
                STATE.update(step="moving",peak=0.,updates=review.updates,draws=review.draws,
                             revisions=set())
            elif STATE["step"]=="moving":
                case=CASES[STATE["i"]][0]
                STATE["revisions"].add(review.motor.state.revision)
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(
                    coordinates(skin)-STATE["neutral"],axis=1).max()))
                if review.proof is None:
                    if not review.motor.active and not review.queue and review.case is None:
                        raise AssertionError(review.status)
                    return .11
                check("Evaluated native motion "+case,STATE["peak"]>.001 and
                      len(STATE["revisions"])>=4 and review.updates-STATE["updates"]>=8)
                check("Reached all segments "+case,all(rows["motor"]["status"]=="reached"
                                                       for rows in review.proof["segments"]))
                hits=review.draws-STATE["draws"]
                if case in ("pursuit","head","distance"):
                    check("Viewport target drawn "+case,hits>0)
                CASE_PROOF[case]={"peak_mesh_delta_m":STATE["peak"],"viewport_marker_draws":hits,
                                  "revisions":len(STATE["revisions"])}
                if case=="pursuit":
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-viewport.png"))
                s.verdict="PASS" if STATE["i"]%2==0 else "FAIL"
                s.note="Automated Blender smoke only"
                check("Verdict persisted "+case,command("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                row=read(live.report)["observations"][-1]
                check("Verdict trace match "+case,row["trace"]["case"]==case and row["verdict"]==s.verdict)
                STATE["i"]+=1
                STATE["step"]="start" if STATE["i"]<len(CASES) else "reset"
            elif STATE["step"]=="reset":
                check("Neutral mesh restored",command("reset")=={"FINISHED"}
                      and np.abs(coordinates(skin)-STATE["neutral"]).max()<2e-6)
                s.left_turn=9.
                check("Joint slider command",command("apply")=={"FINISHED"})
                STATE["step"]="retarget"
            elif STATE["step"]=="retarget":
                s.aim_turn,s.aim_lift,s.depth=-4.,2.,.85
                check("Live target after eye-led shift",review.motor.active and command("aim")=={"FINISHED"})
                check("Pause command",command("pause")=={"FINISHED"})
                STATE.update(step="paused",revision=review.motor.state.revision)
                return .3
            elif STATE["step"]=="paused":
                check("Paused pose is stable",review.motor.state.revision==STATE["revision"])
                check("Resume command",command("pause")=={"FINISHED"})
                STATE["step"]="leave"
            elif STATE["step"]=="leave":
                if review.motor.active:
                    return .11
                check("Live target reached",max(v["fixation_error_deg"] for v in review.feedback["sides"].values())<1e-4)
                check("Exit restores previous mode and removes scratch lid shapes",command("leave")=={"FINISHED"}
                      and bpy.ops.ues24.lab.poll() and bpy.ops.bp8.command.poll()
                      and not any(k.name.startswith(PREFIX) for k in skin.data.shape_keys.key_blocks))
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .11


bpy.app.timers.register(run,first_interval=.30)
