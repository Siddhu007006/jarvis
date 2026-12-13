"""Exercise the real standalone Blender viewport and isolated verdict persistence."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

import ues24_live as live
from BlackPrince.head24.lab import CASES
from BlackPrince.head24.publication import EVIDENCE, PUBLISHED
from BlackPrince.head24.surface import SHAPE
from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, read, sha
from BlackPrince.ues2.blender_surface import coordinates

START = monotonic()
CHECKS, EVALUATED = {}, {}
STATE = {"step":"enter","i":0}


def check(k,value):
    CHECKS[k] = bool(value)
    print("UES24_NATIVE",k,bool(value),flush=True)
    if not value:
        raise AssertionError(k)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":CHECKS,"cases":EVALUATED,
        "error":error,"scratch":str(live.session_file.parent),"run_id":os.environ["BLACKPRINCE_UES24_RUN"],
        "publication_sha256":sha(PUBLISHED),"automated_verdict_file":live.report.name})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda:bpy.ops.wm.quit_blender() and None,first_interval=.15)


def run():
    try:
        if monotonic()-START>155.:
            raise TimeoutError(STATE["step"])
        win = bpy.context.window_manager.windows[0]
        area = next(a for a in win.screen.areas if a.type=="VIEW_3D")
        ui = next(r for r in area.regions if r.type=="UI")
        if ui.active_panel_category!="Black Prince":
            return .2
        region = next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=win,area=area,region=region):
            command = lambda x:bpy.ops.ues24.lab(action=x)
            settings = bpy.context.scene.ues24
            skin = bpy.data.objects["body"]
            review = live.current()
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    win.event_simulate("ESC",value,x=region.x+41,y=region.y+41)
                check("Independent pinned preview reopen",sha(live.session_file)==pinned_sources()[LAB])
                check("Open native cervical Lab",command("enter")=={"FINISHED"} and live.current())
                check("Experimental corrective defaults off",live.current().surface.shape.mute)
                check("Only cervical mode can act",not bpy.ops.ues23r1.lab.poll() and not bpy.ops.ues23.lab.poll()
                      and not bpy.ops.ues22.lab.poll() and not bpy.ops.bp8.command.poll())
                check("Four close-up views",all(command(x)=={"FINISHED"} for x in ("front","side","rear","quarter")))
                check("Visibility switches",command("skin")=={"FINISHED"} and bpy.data.objects["cloth1"].hide_get()
                      and command("dressed")=={"FINISHED"} and not bpy.data.objects["cloth1"].hide_get())
                settings.verdict="PASS"
                check("Unseen review cannot be marked PASS",command("record")=={"CANCELLED"} and not live.report.exists())
                STATE.update(step="start",bind=coordinates(skin))
            elif STATE["step"]=="start":
                case = CASES[STATE["i"]][0]
                settings.case,settings.speed = case,.50
                check("Start "+case,command("review")=={"FINISHED"})
                STATE.update(step="motion",peak=0.,redraws=review.redraws,revisions=set(),quaternions=[])
            elif STATE["step"]=="motion":
                case = CASES[STATE["i"]][0]
                STATE["revisions"].add(review.revision)
                STATE["quaternions"].append(tuple(bpy.data.objects["Armature"].pose.bones["head"].matrix.to_quaternion()))
                STATE["peak"]=max(STATE["peak"],float(np.linalg.norm(coordinates(skin)-STATE["bind"],axis=1).max()))
                if review.proof is None:
                    return .14
                redraws = review.redraws - STATE["redraws"]
                check("Native evaluated motion "+case,STATE["peak"]>.010 and redraws>=8 and len(STATE["revisions"])>=4)
                check("Reached "+case,all(x["motor"]["status"]=="reached" for x in review.proof["segments"]))
                EVALUATED[case] = {"peak_mesh_displacement_m":STATE["peak"],"viewport_updates":redraws,
                                   "sampled_revisions":len(STATE["revisions"]),
                                   "native_first_mid_final_quat_wxyz":[STATE["quaternions"][i]
                                   for i in (0,len(STATE["quaternions"])//2,-1)]}
                if case=="combined":
                    q = review.motor.state.pose
                    on = coordinates(skin)
                    check("Same-pose corrective comparison",command("compare")=={"FINISHED"}
                          and review.motor.state.pose is q
                          and np.max(np.abs(coordinates(skin)-on))>1e-5
                          and command("compare")=={"FINISHED"})
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-viewport.png"))
                settings.verdict = "PASS" if STATE["i"]%2==0 else "FAIL"
                settings.note = "Automated native smoke only"
                check("Immediate write confirmation "+case,command("record")=={"FINISHED"} and review.saved.startswith("Saved"))
                row = read(live.report)["observations"][-1]
                check("Trace saved "+case,row["trace"]["case"]==case and row["verdict"]==settings.verdict)
                STATE["i"]+=1
                STATE["step"]="start" if STATE["i"]<len(CASES) else "manual"
            elif STATE["step"]=="manual":
                check("Exact neutral reset",command("reset")=={"FINISHED"} and
                      np.max(np.abs(coordinates(skin)-STATE["bind"]))<2e-6)
                settings.head_pitch=15.
                settings.head_turn=12.
                check("Apply independent head controls",command("apply")=={"FINISHED"})
                STATE["step"]="retarget"
            elif STATE["step"]=="retarget":
                if not review.motor.active:
                    raise AssertionError("Expected active motion before aiming")
                settings.target_turn,settings.target_height=-22.,11.
                check("Submit moving target during motion",command("aim")=={"FINISHED"})
                check("Pause native playback",command("pause")=={"FINISHED"} and review.paused)
                STATE.update(step="paused",revision=review.revision)
                return .25
            elif STATE["step"]=="paused":
                check("Pause holds Blender pose",STATE["revision"]==review.revision)
                check("Resume native playback",command("pause")=={"FINISHED"} and not review.paused)
                STATE["step"]="end"
            elif STATE["step"]=="end":
                if review.motor.active:
                    return .14
                check("Retarget reached spatial point",review.model.error_deg(review.motor.state.pose.transforms,review.point)<.35)
                check("Close restores legacy Lab",command("leave")=={"FINISHED"} and
                      bpy.ops.bp8.command.poll() and skin.data.shape_keys.key_blocks.get(SHAPE) is None)
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .10


bpy.app.timers.register(run,first_interval=.30)
