"""Verify dedicated reconstruction guides in the real Blender viewport."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues26r2_live as live
from BlackPrince.face26.surface import KEY
from BlackPrince.face26r2.publication import EVIDENCE,PUBLISHED
from BlackPrince.face26r2.review_plan import CASES
from BlackPrince.ues.publication import LAB,atomic_json,pinned_sources,read,sha
from BlackPrince.ues2.blender_surface import coordinates

START=monotonic()
CHECKS,EVALUATED={},{}
STATE={"step":"enter","i":0}


def check(name,condition):
    CHECKS[name]=bool(condition)
    print("UES26R2_NATIVE",name,bool(condition),flush=True)
    if not condition:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,
        "cases":EVALUATED,"error":error,"run_id":os.environ["BLACKPRINCE_UES26R2_RUN"],
        "scratch":str(live.session_file.parent),"publication_sha256":sha(PUBLISHED),
        "automated_verdict_file":live.report.name})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def verify():
    try:
        if monotonic()-START>155.:
            raise TimeoutError((STATE["step"],STATE["i"],live.current().status if live.current() else None))
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        sidebar=next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince":
            return .20
        region=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=win,area=area,region=region):
            act=lambda a:bpy.ops.ues26r2.lab(action=a)
            scene=bpy.context.scene
            p,s=scene.ues26r2,scene.ues26r1
            skin=bpy.data.objects["body"]
            review=live.current()
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",value,x=region.x+40,y=region.y+40)
                check("Independently reopened pinned Lab",sha(live.session_file)==pinned_sources()[LAB])
                check("Native R2 opens",act("enter")=={"FINISHED"} and live.current())
                check("Default ocular parity path",live.current().surface.show_source_lid)
                check("Exclusive physical authority",not bpy.ops.ues26r1.lab.poll()
                      and not bpy.ops.ues25.lab.poll() and not bpy.ops.bp8.command.poll())
                check("Three observation angles",all(act(x)=={"FINISHED"} for x in ("side","quarter","front")))
                check("Hair control",act("hair")=={"FINISHED"} and bpy.data.objects["hair"].hide_get()
                      and act("hair")=={"FINISHED"} and not bpy.data.objects["hair"].hide_get())
                check("Wire control",act("wire")=={"FINISHED"} and skin.show_wire
                      and act("wire")=={"FINISHED"} and not skin.show_wire)
                s.verdict="PASS"
                check("Unsampled verdict refused",act("record")=={"CANCELLED"} and not live.report.exists())
                STATE.update(step="start",neutral=coordinates(skin))
            elif STATE["step"]=="start":
                case=CASES[STATE["i"]][0]
                p.case,s.side,s.intensity,s.speed,s.hold=case,value_side(case),1.,.50,.25
                check("Start "+case,act("group")=={"FINISHED"})
                STATE.update(step="run",peak=0.,revisions=set())
            elif STATE["step"]=="run":
                case=CASES[STATE["i"]][0]
                STATE["revisions"].add(review.motor.state.revision)
                STATE["peak"]=max(STATE["peak"],float(np.max(abs(coordinates(skin)-STATE["neutral"]))))
                if review.proof is None:
                    if not review.case and not review.motor.active:
                        raise AssertionError(review.status)
                    return .10
                rows=review.proof["segments"]
                check("Four levels reached "+case,len(rows)%4==0 and rows[-1]["intermediate_peak"]
                      and all(row["motor"]["status"]=="reached" for row in rows))
                check("Evaluated mesh travel "+case,STATE["peak"]>.001 and len(STATE["revisions"])>=7)
                STATE.update(step="held",revision=review.motor.state.revision,end=coordinates(skin))
                return .25
            elif STATE["step"]=="held":
                case=CASES[STATE["i"]][0]
                check("Peak stays held "+case,review.motor.state.revision==STATE["revision"]
                      and np.max(abs(coordinates(skin)-STATE["end"]))<2e-6)
                if case=="brow_raise":
                    check("Same-view neutral comparison",act("neutral_preview")=={"FINISHED"}
                          and np.max(abs(coordinates(skin)-STATE["neutral"]))<2e-6
                          and act("neutral_preview")=={"FINISHED"}
                          and np.max(abs(coordinates(skin)-STATE["end"]))<2e-6)
                if case=="ocular":
                    check("Compare experimental lid at exact pose",act("source_lid")=={"FINISHED"}
                          and not review.surface.show_source_lid
                          and np.max(abs(coordinates(skin)-STATE["end"]))>1e-5
                          and review.motor.state.revision==STATE["revision"])
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-lid-comparison.png"))
                    check("Restore inherited path",act("source_lid")=={"FINISHED"}
                          and np.max(abs(coordinates(skin)-STATE["end"]))<2e-6)
                s.verdict="FAIL" if case=="ocular" else "PASS"
                s.note="Automated Blender smoke only"
                check("Immediate save "+case,act("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                row=read(live.report)["observations"][-1]
                check("Trace matches "+case,row["case"]==case and row["trace"]["revision"]==STATE["revision"])
                EVALUATED[case]={"observed_motion_m":STATE["peak"],"segments":len(row["trace"]["segments"]),
                                 "revisions":len(STATE["revisions"])}
                STATE["i"]+=1
                STATE["step"]="start" if STATE["i"]<len(CASES) else "done"
            elif STATE["step"]=="done":
                check("Neutral reset",act("reset")=={"FINISHED"}
                      and np.max(abs(coordinates(skin)-STATE["neutral"]))<2e-6)
                check("Close restores original controls",act("leave")=={"FINISHED"}
                      and bpy.ops.ues26r1.lab.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(KEY) is None)
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .10


def value_side(case):
    return "right" if case=="lids" else "both"


bpy.app.timers.register(verify,first_interval=.30)
