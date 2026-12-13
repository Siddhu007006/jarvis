"""Exercise the owner controls and evaluated mesh in a real Blender window."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues27_live as live
from BlackPrince.face26.surface import KEY
from BlackPrince.oral27.publication import EVIDENCE,PUBLISHED
from BlackPrince.oral27.review_plan import CASES
from BlackPrince.ues.publication import LAB,atomic_json,pinned_sources,read,sha
from BlackPrince.ues2.blender_surface import coordinates

START=monotonic()
STATE={"phase":"enter","i":0}
CHECKS,TESTS={},{}
ALL=(*[r[0] for r in CASES],"isolated","combined")


def check(name,condition):
    CHECKS[name]=bool(condition)
    print("UES27_NATIVE",name,bool(condition),flush=True)
    if not condition:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,"cases":TESTS,
                "error":error,"run_id":os.environ["BLACKPRINCE_UES27_RUN"],"scratch":str(live.session_file.parent),
                "publication_sha256":sha(PUBLISHED),"automated_verdict_file":live.report.name})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def verify():
    try:
        if monotonic()-START>124.:
            raise TimeoutError((STATE["phase"],STATE["i"],live.current().status if live.current() else None))
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        region=next(r for r in area.regions if r.type=="WINDOW")
        sidebar=next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince":
            return .20
        with bpy.context.temp_override(window=win,area=area,region=region):
            def act(action):
                return bpy.ops.ues27.lab(action=action)
            scene=bpy.context.scene
            settings=scene.ues27
            skin=bpy.data.objects["body"]
            review=live.current()
            phase=STATE["phase"]
            if phase=="enter":
                bpy.context.preferences.view.show_splash=False
                for v in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",v,x=region.x+35,y=region.y+35)
                check("Independent pinned Lab reopen",sha(live.session_file)==pinned_sources()[LAB])
                check("Open in a real viewport",act("enter")=={"FINISHED"} and live.current())
                check("No competing review authority",not bpy.ops.ues26r2.lab.poll()
                      and not bpy.ops.ues25.lab.poll() and not bpy.ops.bp8.command.poll())
                check("Native close-ups",all(act(x)=={"FINISHED"} for x in ("side","quarter","cavity","front")))
                check("Hair inspection toggle",act("hair")=={"FINISHED"} and bpy.data.objects["hair"].hide_get()
                      and act("hair")=={"FINISHED"} and not bpy.data.objects["hair"].hide_get())
                settings.verdict="PASS"
                check("Unexercised movement receives no automated verdict",act("record")=={"CANCELLED"}
                      and not live.report.exists())
                STATE.update(phase="start",neutral=coordinates(skin),ids=live.current().surface.local)
            elif phase=="start":
                case=ALL[STATE["i"]]
                settings.speed,settings.intensity=.50,1.
                if case=="isolated":
                    settings.channel,settings.amount="lower_drop",.83
                    check("Start isolation",act("isolated")=={"FINISHED"})
                elif case=="combined":
                    settings.opening,settings.extension,settings.left_corner=.61,.55,.73
                    check("Start combined sliders",act("manual")=={"FINISHED"})
                else:
                    settings.case=case
                    check("Start "+case,act("guide")=={"FINISHED"})
                STATE.update(phase="run",peak=0.,revs=set())
            elif phase=="run":
                case=ALL[STATE["i"]]
                STATE["revs"].add(review.motor.state.revision)
                travel=(coordinates(skin)-STATE["neutral"])[STATE["ids"]]
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(travel,axis=1).max()))
                if review.proof is None:
                    if not review.case and not review.motor.active:
                        raise AssertionError(review.status)
                    return .09
                check("Evaluated viewport motion "+case,STATE["peak"]>.001 and len(STATE["revs"])>=5)
                STATE.update(phase="hold",revision=review.motor.state.revision,end=coordinates(skin))
                return .23
            elif phase=="hold":
                case=ALL[STATE["i"]]
                check("Held pose "+case,review.motor.state.revision==STATE["revision"]
                      and np.array_equal(coordinates(skin),STATE["end"]))
                if case=="tongue":
                    check("Cavity close-up",act("cavity")=={"FINISHED"})
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-cavity.png"))
                    check("Neutral comparison and restore",act("compare")=={"FINISHED"}
                          and np.array_equal(coordinates(skin),STATE["neutral"])
                          and act("compare")=={"FINISHED"} and np.array_equal(coordinates(skin),STATE["end"])
                          and review.motor.state.revision==STATE["revision"])
                    act("front")
                settings.verdict="PASS"
                settings.note="Automated native Blender smoke only"
                check("Persist "+case,act("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                rows=read(live.report)["observations"]
                ids=[x["trace"]["id"] for x in rows]
                check("Distinct matching trace "+case,rows[-1]["trace"]["revision"]==STATE["revision"]
                      and len(ids)==len(set(ids)) and all(s["motor"]["status"]=="reached"
                      for s in rows[-1]["trace"]["segments"]))
                TESTS[case]={"revisions":len(STATE["revs"]),"peak_evaluated_mesh_mm":1000.*STATE["peak"],
                             "segments":len(rows[-1]["trace"]["segments"])}
                STATE["i"]+=1
                STATE["phase"]="start" if STATE["i"]<len(ALL) else "done"
            elif phase=="done":
                check("Exact native reset",act("reset")=={"FINISHED"}
                      and np.array_equal(coordinates(skin),STATE["neutral"]))
                check("Normal review cleanup",act("leave")=={"FINISHED"} and bpy.ops.ues26r2.lab.poll()
                      and bpy.ops.bp8.command.poll() and skin.data.shape_keys.key_blocks.get(KEY) is None)
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .09


bpy.app.timers.register(verify,first_interval=.30)
