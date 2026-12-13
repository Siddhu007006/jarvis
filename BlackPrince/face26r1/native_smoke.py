"""Verify peak holds, neutral comparison and real Blender owner interaction."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues26r1_live as live
from BlackPrince.face26.surface import KEY
from BlackPrince.face26r1.publication import EVIDENCE,PUBLISHED
from BlackPrince.face26r1.ranges import CASES
from BlackPrince.ues.publication import LAB,atomic_json,pinned_sources,read,sha
from BlackPrince.ues2.blender_surface import coordinates

START=monotonic()
CHECKS,EVALUATED={},{}
STATE={"step":"enter","i":0}


def check(name,result):
    CHECKS[name]=bool(result)
    print("UES26R1_NATIVE",name,bool(result),flush=True)
    if not result:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,
        "cases":EVALUATED,"error":error,"run_id":os.environ["BLACKPRINCE_UES26R1_RUN"],
        "scratch":str(live.session_file.parent),"publication_sha256":sha(PUBLISHED),
        "automated_verdict_file":live.report.name})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def run():
    try:
        if monotonic()-START>155.:
            raise TimeoutError((STATE["step"],STATE["i"],live.current().status if live.current() else None))
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        ui=next(r for r in area.regions if r.type=="UI")
        if ui.active_panel_category!="Black Prince":
            return .2
        region=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=win,area=area,region=region):
            command=lambda x:bpy.ops.ues26r1.lab(action=x)
            s=bpy.context.scene.ues26r1
            skin=bpy.data.objects["body"]
            review=live.current()
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",value,x=region.x+40,y=region.y+40)
                check("Hash-pinned native Lab reopen",sha(live.session_file)==pinned_sources()[LAB])
                check("Open native R1 mode",command("enter")=={"FINISHED"} and live.current())
                check("Exclusive authority",not bpy.ops.ues26.lab.poll() and not bpy.ops.ues25.lab.poll()
                      and not bpy.ops.bp8.command.poll())
                check("Close-up and upper body views",all(command(x)=={"FINISHED"} for x in
                      ("front","side","quarter","torso","torso")))
                check("Skin-only and dressed",command("skin")=={"FINISHED"} and bpy.data.objects["cloth1"].hide_get()
                      and command("skin")=={"FINISHED"} and not bpy.data.objects["cloth1"].hide_get())
                check("Native material and solid toggles",command("material")=={"FINISHED"}
                      and area.spaces.active.shading.type=="MATERIAL" and command("solid")=={"FINISHED"}
                      and area.spaces.active.shading.type=="SOLID")
                check("Hair hide and restore",command("hair")=={"FINISHED"} and bpy.data.objects["hair"].hide_get()
                      and command("hair")=={"FINISHED"} and not bpy.data.objects["hair"].hide_get())
                s.verdict="PASS"
                check("Unseen verdict refused",command("record")=={"CANCELLED"} and not live.report.exists())
                STATE.update(step="start",neutral=coordinates(skin))
            elif STATE["step"]=="start":
                key=CASES[STATE["i"]][0]
                s.case,s.intensity,s.speed,s.hold=key,1.,.50,.25
                check("Start "+key,command("group")=={"FINISHED"})
                STATE.update(step="moving",peak=0.,revisions=set())
            elif STATE["step"]=="moving":
                key=CASES[STATE["i"]][0]
                STATE["revisions"].add(review.motor.state.revision)
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(
                    coordinates(skin)-STATE["neutral"],axis=1).max()))
                if review.proof is None:
                    if not review.case and not review.motor.active:
                        raise AssertionError(review.status)
                    return .11
                check("Evaluated mesh motion "+key,STATE["peak"]>.001 and len(STATE["revisions"])>=8)
                trace=review.proof["segments"]
                check("Three-level progression and final peak "+key,len(trace)%3==0
                      and all(x["motor"]["status"]=="reached" for x in trace)
                      and trace[-1]["intermediate_peak"] and review.surface.applied_max_mm>1.)
                STATE.update(step="held",held_revision=review.motor.state.revision,held=coordinates(skin))
                return .28
            elif STATE["step"]=="held":
                key=CASES[STATE["i"]][0]
                check("Peak held "+key,review.motor.state.revision==STATE["held_revision"]
                      and np.max(np.abs(coordinates(skin)-STATE["held"]))<2e-6)
                if key=="brow_raise":
                    check("Same-view neutral comparison",command("neutral_preview")=={"FINISHED"}
                          and np.max(np.abs(coordinates(skin)-STATE["neutral"]))<2e-6
                          and review.motor.state.revision==STATE["held_revision"]
                          and command("neutral_preview")=={"FINISHED"}
                          and np.max(np.abs(coordinates(skin)-STATE["held"]))<2e-6)
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-held-peak.png"))
                if key=="ocular":
                    check("Same-pose corrected comparison",command("compare")=={"FINISHED"}
                          and review.motor.state.revision==STATE["held_revision"]
                          and np.max(np.abs(coordinates(skin)-STATE["held"]))>1e-5
                          and command("compare")=={"FINISHED"})
                s.verdict="PASS" if STATE["i"]%2==0 else "FAIL"
                s.note="Automated Blender smoke only"
                check("Immediate verdict "+key,command("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                row=read(live.report)["observations"][-1]
                check("Trace evidence "+key,row["case"]==key and row["trace"]["revision"]==STATE["held_revision"])
                EVALUATED[key]={"mesh_delta_m":STATE["peak"],"held_local_mm":review.surface.per_side_mm,
                                "trace_segments":len(row["trace"]["segments"]),
                                "distinct_revisions":len(STATE["revisions"])}
                STATE["i"]+=1
                STATE["step"]="start" if STATE["i"]<len(CASES) else "channel"
            elif STATE["step"]=="channel":
                s.channel,s.side,s.intensity="brow_draw","right",.66
                check("Individual right-side sweep",command("channel")=={"FINISHED"})
                STATE["step"]="measure"
            elif STATE["step"]=="measure":
                if review.proof is None:
                    return .11
                check("Chosen intensity achieved",abs(review.feedback["requested"]["right"]["brow_draw"]-.66)<1e-6)
                check("Opposite side stayed neutral",review.surface.per_side_mm["left"]==0.)
                s.channel,s.intensity="nose_wrinkle",.75
                check("Manual add to held activation",command("apply")=={"FINISHED"})
                STATE["step"]="combined"
            elif STATE["step"]=="combined":
                if review.motor.active:
                    return .11
                raw=review.feedback["requested"]["right"]
                check("Manual channels compose",abs(raw["brow_draw"]-.66)<1e-6 and abs(raw["nose_wrinkle"]-.75)<1e-6)
                s.channel,s.intensity="brow_draw",0.
                check("Release a single channel",command("apply")=={"FINISHED"})
                STATE["step"]="released"
            elif STATE["step"]=="released":
                if review.motor.active:
                    return .11
                raw=review.feedback["requested"]["right"]
                check("Other activation survives release",raw["brow_draw"]<1e-6 and abs(raw["nose_wrinkle"]-.75)<1e-6)
                check("Exact reset",command("reset")=={"FINISHED"} and
                      np.max(np.abs(coordinates(skin)-STATE["neutral"]))<2e-6)
                check("Exit restores previous controls",command("leave")=={"FINISHED"}
                      and bpy.ops.ues26.lab.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(KEY) is None)
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .11


bpy.app.timers.register(run,first_interval=.30)
