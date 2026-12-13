"""Real Blender window, evaluated motion, lifecycle and owner-trace smoke."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues28_live as live
from BlackPrince.hair28.publication import EVIDENCE,PUBLISHED
from BlackPrince.hair28.review_plan import CASES
from BlackPrince.ues.publication import LAB,atomic_json,pinned_sources,read,sha
from BlackPrince.ues2.blender_surface import coordinates

START=monotonic()
STATE={"phase":"enter","i":0}
CHECKS,TESTS={},{}
CASES=tuple(r[0] for r in CASES)


def check(name,condition):
    CHECKS[name]=bool(condition)
    print("UES28_NATIVE",name,bool(condition),flush=True)
    if not condition:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,"cases":TESTS,
         "error":error,"run_id":os.environ["BLACKPRINCE_UES28_RUN"],"scratch":str(live.session_file.parent),
         "publication_sha256":sha(PUBLISHED),"automated_verdict_file":live.report.name})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def verify():
    try:
        if monotonic()-START>130.:
            raise TimeoutError((STATE["phase"],STATE["i"],live.current().status if live.current() else None))
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        region=next(r for r in area.regions if r.type=="WINDOW")
        sidebar=next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince":
            return .20
        with bpy.context.temp_override(window=win,area=area,region=region):
            def act(action):
                return bpy.ops.ues28.lab(action=action)
            p=bpy.context.scene.ues28
            mesh=bpy.data.objects["hair"]
            review=live.current()
            phase=STATE["phase"]
            if phase=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",value,x=region.x+34,y=region.y+34)
                check("Independent scratch reopen",sha(live.session_file)==pinned_sources()[LAB])
                check("Open native Lab",act("enter")=={"FINISHED"} and live.current())
                check("Exclusive owner",not bpy.ops.ues27.lab.poll() and not bpy.ops.bp8.command.poll())
                check("Inspection views",all(act(a)=={"FINISHED"} for a in ("front","side","rear","quarter","closeup")))
                check("Overlay installed",act("overlay")=={"FINISHED"} and live.current().overlay is not None)
                p.verdict="PASS"
                check("Verdict needs a completed trace",act("record")=={"CANCELLED"} and not live.report.exists())
                STATE.update(phase="start",neutral=coordinates(mesh))
            elif phase=="start":
                case=CASES[STATE["i"]]
                p.case,p.speed=case,.46
                check("Start "+case,act("guide")=={"FINISHED"})
                STATE.update(phase="motion",peak=0.,mesh_peak=0.,stamps=set(),paused=False)
            elif phase=="motion":
                case=CASES[STATE["i"]]
                frame=review.motor.frame
                STATE["stamps"].add(frame.feedback["sample"])
                STATE["peak"]=max(STATE["peak"],*frame.feedback["deflection_mm"].values())
                mesh_travel=1000.*np.linalg.norm(coordinates(mesh)-STATE["neutral"],axis=1)
                STATE["mesh_peak"]=max(STATE["mesh_peak"],float(mesh_travel.max()))
                if case=="rapid" and not STATE["paused"] and review.motor.active:
                    check("Pause",act("pause")=={"FINISHED"})
                    STATE.update(phase="paused",paused=True,held=coordinates(mesh),serial=frame.feedback["sample"])
                    return .28
                if review.proof is None:
                    return .085
                check("Visible evaluated motion "+case,STATE["mesh_peak"]>1. and STATE["peak"]>1.
                      and len(STATE["stamps"])>=8
                      and all(s["physics_updates"]>5 for s in review.proof["segments"]))
                p.verdict="PASS"
                p.note="Automated real Blender check"
                check("Persist "+case,act("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                rows=read(live.report)["observations"]
                ids={r["trace"]["id"] for r in rows}
                check("Distinct live trace "+case,len(ids)==len(rows) and rows[-1]["case"]==case
                      and rows[-1]["trace"]["body_revision"]==review.motor.state.revision)
                TESTS[case]={"max_endpoint_mm":STATE["peak"],"max_evaluated_mesh_mm":STATE["mesh_peak"],
                             "distinct_viewport_samples":len(STATE["stamps"])}
                if case=="air":
                    check("Freeze exact body pose",act("pause")=={"FINISHED"})
                    before=coordinates(mesh)
                    revision=review.motor.state.revision
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-airflow.png"))
                    check("Physics off changes evaluated hair at fixed pose",act("physics")=={"FINISHED"}
                      and np.max(abs(before-coordinates(mesh)))>.001 and review.motor.state.revision==revision)
                    check("Physics resumes",act("physics")=={"FINISHED"} and act("pause")=={"FINISHED"})
                STATE["i"]+=1
                STATE["phase"]="start" if STATE["i"]<len(CASES) else "cancel_start"
            elif phase=="paused":
                check("Native mesh and frame serial freeze",np.array_equal(coordinates(mesh),STATE["held"])
                      and review.motor.frame.feedback["sample"]==STATE["serial"])
                check("Resume",act("pause")=={"FINISHED"})
                STATE["phase"]="motion"
            elif phase=="cancel_start":
                p.yaw,p.tilt=20.,5.
                check("Live target",act("target")=={"FINISHED"})
                STATE["phase"]="retarget"
            elif phase=="retarget":
                if not review.motor.active:
                    return .08
                p.yaw=-16.
                check("Retarget during motion",act("target")=={"FINISHED"})
                STATE["phase"]="cancel"
            elif phase=="cancel":
                check("Cancellation",act("cancel")=={"FINISHED"})
                STATE["phase"]="end"
            elif phase=="end":
                if review.motor.active:
                    return .08
                check("Cancellation settles",review.motor.feedback.status=="cancelled")
                check("Exact independent neutral reset",act("reset")=={"FINISHED"}
                      and np.array_equal(coordinates(mesh),STATE["neutral"]))
                check("Overlay removed",act("overlay")=={"FINISHED"} and review.overlay is None)
                check("Leave and restore prior controls",act("leave")=={"FINISHED"}
                      and bpy.ops.ues27.lab.poll() and bpy.ops.bp8.command.poll())
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .085


bpy.app.timers.register(verify,first_interval=.25)
