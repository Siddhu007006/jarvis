"""Verify the actual visible R1 desktop path and isolated owner workflow."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

from BlackPrince.hand23r1.publication import EVIDENCE,PUBLISHED
from BlackPrince.hand23r1.surface import SHAPE
from BlackPrince.ues.publication import LAB,atomic_json,pinned_sources,read,sha
from BlackPrince.ues2.blender_surface import coordinates
import ues23r1_live as lab

START=monotonic()
CASES=("arch","cylinder","sphere","box","size","both")
STATE={"step":"enter","i":0}
CHECKS={}
EVIDENCE_BY_CASE={}


def check(name,value):
    CHECKS[name]=bool(value)
    print("UES23_R1_NATIVE",name,bool(value),flush=True)
    if not value:
        raise AssertionError(name)


def done(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,
      "cases":EVIDENCE_BY_CASE,"error":error,"scratch":str(lab.session_file.parent),
      "run_id":os.environ["BLACKPRINCE_UES23R1_RUN"],"publication_sha256":sha(PUBLISHED)})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def run():
    try:
        if monotonic()-START>180.:
            raise TimeoutError(STATE["step"])
        win=bpy.context.window_manager.windows[0]
        area=next(a for a in win.screen.areas if a.type=="VIEW_3D")
        ui=next(r for r in area.regions if r.type=="UI")
        if ui.active_panel_category!="Black Prince":
            return .2
        region=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=win,area=area,region=region):
            action=lambda a:bpy.ops.ues23r1.lab(action=a)
            settings=bpy.context.scene.ues23r1
            skin=bpy.data.objects["body"]
            cloth=bpy.data.objects["cloth1"]
            this=lab.current()
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",value,x=region.x+41,y=region.y+41)
                check("Original scratch file independently reopened",sha(lab.session_file)==pinned_sources()[LAB])
                check("Enter updated Hand Lab",action("enter")=={"FINISHED"} and lab.current())
                check("Exclusive pose owner",not bpy.ops.ues23.lab.poll() and not bpy.ops.ues22.lab.poll()
                      and not bpy.ops.bp8.command.poll())
                check("Skin and dressed visibility",action("skin")=={"FINISHED"} and cloth.hide_get()
                      and action("dressed")=={"FINISHED"} and not cloth.hide_get())
                check("Four close-up views",all(action(x)=={"FINISHED"} for x in ("radial","dorsal","palm","quarter")))
                settings.verdict="PASS"
                check("Unobserved verdict refused",action("record")=={"CANCELLED"})
                settings.verdict="NOT TESTED"
                STATE.update(step="start",bind=coordinates(skin))
            elif STATE["step"]=="start":
                case=CASES[STATE["i"]]
                settings.case,settings.speed=case,.50
                settings.side="right" if case=="sphere" else "left"
                settings.angle=18. if case=="box" else 0.
                check("Start "+case,action("review")=={"FINISHED"})
                STATE.update(step="active",ref=coordinates(skin),revs=set(),peak=0.,
                             matrices={},paused=None)
            elif STATE["step"]=="active":
                case=CASES[STATE["i"]]
                rev=this.motor.state.revision
                STATE["revs"].add(rev)
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(coordinates(skin)-STATE["ref"],axis=1).max()))
                for side,obj in this.objects.items():
                    fixture=this.fixture[side]
                    signature=(side,fixture.shape.radius,fixture.shape.kind,fixture.anchor.position_m)
                    location=tuple(obj.location)
                    if signature in STATE["matrices"]:
                        if STATE["matrices"][signature]!=location:
                            raise AssertionError("Fixture moved with wrist")
                    else:
                        STATE["matrices"][signature]=location
                if case=="arch" and STATE["paused"] is None and len(STATE["revs"])>4:
                    check("Pause review",action("pause")=={"FINISHED"} and this.paused)
                    STATE["paused"]=rev
                    return .26
                if isinstance(STATE["paused"],int):
                    check("Paused pose holds",rev==STATE["paused"])
                    check("Resume review",action("pause")=={"FINISHED"} and not this.paused)
                    STATE["paused"]="completed"
                if this.complete is None:
                    return .14
                trace=this.complete["segments"]
                check("Visible geometry changes "+case,STATE["peak"]>.010 and len(STATE["revs"])>=8)
                check("Trace matches "+case,trace and all(x["motor"]["status"]=="reached" for x in trace))
                if case!="arch":
                    check("Stationary visible object "+case,bool(STATE["matrices"]) and this.fixture_draws>0)
                    outcome=[c for row in trace if row["phase"]=="closure" for c in row["contact"].values()]
                    check("Mesh and proxy classified "+case,bool(outcome) and all(
                        x["disposition"] in ("MESH_INTERFERENCE","PATH_INTERFERENCE","MESH_CONTACT_INCOMPLETE",
                                             "SAMPLED_STATIC_WRAP","UNREACHABLE") for x in outcome))
                if case=="size":
                    check("Two radii in one guided review",len({k[1] for k in STATE["matrices"]})==2)
                if case=="both":
                    check("Both hands tested independently",{k[0] for k in STATE["matrices"]}=={"left","right"})
                if case=="cylinder":
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-cylinder.png"))
                EVIDENCE_BY_CASE[case]={"revisions":len(STATE["revs"]),"peak_displacement_m":STATE["peak"],
                   "segments":len(trace),"fixture_count":len(STATE["matrices"]),
                   "endpoint_outcomes":[r["disposition"] for row in trace if row["phase"]=="closure"
                                        for r in row["contact"].values()]}
                settings.note="Automated workflow validation. Owner visual acceptance pending."
                check("Owner trace saved "+case,action("record")=={"FINISHED"} and
                     read(lab.report)["observations"][-1]["trace"]["case"]==case)
                if case=="arch":
                    check("Duplicate identical evidence prevented",action("record")=={"CANCELLED"})
                STATE["i"]+=1
                STATE["step"]="start" if STATE["i"]<len(CASES) else "compare"
            elif STATE["step"]=="compare":
                settings.side="left"
                check("Set independent palm manually",action("palm")=={"FINISHED"})
                STATE["step"]="compare_wait"
            elif STATE["step"]=="compare_wait":
                if this.queue or this.motor.active:
                    return .14
                p=this.motor.state
                a=coordinates(skin)
                check("Corrective comparison at identical bone pose",action("compare")=={"FINISHED"}
                      and this.surface.shape.mute and p==this.motor.state and np.max(abs(a-coordinates(skin)))>.0002
                      and action("compare")=={"FINISHED"})
                bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-palm.png"))
                check("Restore bind and remove object fixtures",action("reset")=={"FINISHED"} and not this.objects
                      and np.max(abs(coordinates(skin)-STATE["bind"]))<2e-7)
                check("Restore old hand tools",action("leave")=={"FINISHED"} and bpy.ops.ues23.lab.poll()
                      and bpy.ops.ues22.lab.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(SHAPE) is None)
                check("Scratch blend bytes unchanged",sha(lab.session_file)==pinned_sources()[LAB])
                done()
                return None
    except Exception:
        done(traceback.format_exc())
        return None
    return .14


bpy.app.timers.register(run,first_interval=1.4)
