"""Exercise the real Blender UI timer, evaluated meshes and gated owner records."""
import os
import traceback
from time import monotonic

import bpy
import numpy as np

from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, read, sha
from BlackPrince.ues2.blender_surface import coordinates
from BlackPrince.shoulder21.publication import EVIDENCE,PUBLISHED
from BlackPrince.shoulder21.surface import SHAPE
import ues21_live_lab as lab

START=monotonic()
CHECKS={}
STATE={"phase":"enter","frames":set(),"skin_delta_m":0.}


def check(name,result):
    CHECKS[name]=bool(result)
    print("UES21_NATIVE",name,bool(result),flush=True)
    if not result:
        raise AssertionError(name)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,
         "run_id":os.environ["BLACKPRINCE_UES21_SMOKE_ID"],"publication_sha256":sha(PUBLISHED),
         "error":error,"scratch":str(lab.session_file.parent),"distinct_pose_revisions":len(STATE["frames"]),
         "observed_skin_delta_m":STATE["skin_delta_m"],"draws":lab.draws()})
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.1)


def step():
    try:
        if monotonic()-START>105.:
            raise TimeoutError(STATE["phase"])
        window=bpy.context.window_manager.windows[0]
        area=next(a for a in window.screen.areas if a.type=="VIEW_3D")
        side=next(r for r in area.regions if r.type=="UI")
        if side.active_panel_category!="Black Prince":
            return .25
        view=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=window,area=area,region=view):
            action=lambda name:bpy.ops.ues21.lab(action=name)
            skin=bpy.data.objects["body"]
            cloth=bpy.data.objects["cloth1"]
            settings=bpy.context.scene.ues21
            if STATE["phase"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    window.event_simulate("ESC",value,x=view.x+50,y=view.y+50)
                check("Hash-pinned independent reopen",sha(lab.session_file)==pinned_sources()[LAB])
                check("Open Shoulder Lab",action("enter")=={"FINISHED"} and lab.active())
                check("Single motion publisher",not bpy.ops.ues20.lab.poll() and not bpy.ops.ues1.control.poll()
                      and not bpy.ops.ues0.preview.poll() and not bpy.ops.bp8.command.poll())
                check("Skin and Dressed",action("skin")=={"FINISHED"} and cloth.hide_get()
                      and action("dressed")=={"FINISHED"} and not cloth.hide_get())
                check("Rear side and three-quarter views",all(action(v)=={"FINISHED"} for v in ("rear","side","three_quarter")))
                settings.case="high"
                settings.verdict="PASS"
                check("Prevents stale owner verdict",action("record")=={"CANCELLED"} and not lab.report.exists())
                settings.verdict="NOT TESTED"
                settings.speed=.32
                STATE["initial"]=coordinates(skin)
                check("Start high bilateral sequence",action("review")=={"FINISHED"})
                STATE["phase"]="running"
            elif STATE["phase"]=="running":
                motor=lab.motor()
                STATE["frames"].add(motor.state.revision)
                STATE["skin_delta_m"]=max(STATE["skin_delta_m"],
                     float(np.linalg.norm(coordinates(skin)-STATE["initial"],axis=1).max()))
                if not lab.completed():
                    return .13
                check("Worker timer advances visible mesh",STATE["skin_delta_m"]>.10 and len(STATE["frames"])>=12)
                check("Axes drawn by visible viewport",lab.draws()>0)
                trace=lab.completed()
                check("Three terminal guided segments",trace["case"]=="high" and len(trace["segments"])==3
                      and all(r["status"]=="reached" for r in trace["segments"]))
                check("Actual final bilateral elevation",all(s["measured_elevation_deg"]>159.
                      for s in trace["segments"][-1]["anatomy"]["sides"].values()))
                check("Same-pose corrective toggle",action("compare")=={"FINISHED"}
                      and skin.data.shape_keys.key_blocks[SHAPE].mute and action("compare")=={"FINISHED"}
                      and not skin.data.shape_keys.key_blocks[SHAPE].mute)
                bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-high.png"))
                settings.note="Automation only. Owner verdict remains NOT TESTED."
                check("Evidence stored separately",action("record")=={"FINISHED"} and
                      read(lab.report)["observations"][0]["completed_trace"]["case"]=="high")
                settings.case="left"
                check("Start second guide from a non-bind pose",action("review")=={"FINISHED"})
                STATE["phase"]="right-holds"
            elif STATE["phase"]=="right-holds":
                if not lab.completed():
                    return .13
                trace=lab.completed()["segments"]
                check("Continuous return to bind before independent guide",len(trace)==5 and all(
                      abs(row["goal"]["elevation_deg"]-90.)<1e-5
                      for row in trace[0]["anatomy"]["sides"].values()))
                check("Right arm holds bind throughout left guide",all(abs(row["anatomy"]["sides"]
                      ["right"]["goal"]["elevation_deg"]-90.)<1e-5 for row in trace))
                check("Reset skin and motor at bind",action("reset")=={"FINISHED"} and
                      np.max(abs(coordinates(skin)-STATE["initial"]))<2e-7)
                settings.verdict="PASS"
                check("Reset invalidates completed-case verdict",action("record")=={"CANCELLED"})
                check("Restore all earlier panels and remove scratch shape",action("leave")=={"FINISHED"} and
                      bpy.ops.ues20.lab.poll() and bpy.ops.ues1.control.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(SHAPE) is None)
                check("Source scratch binary unchanged",sha(lab.session_file)==pinned_sources()[LAB])
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .13


bpy.app.timers.register(step,first_interval=1.5)
