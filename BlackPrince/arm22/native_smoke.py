"""Run all six guides through the timer in a visible Blender window."""
import os
from time import monotonic
import traceback

import bpy
import numpy as np

from BlackPrince.arm22.publication import EVIDENCE, PUBLISHED
from BlackPrince.arm22.surface import SHAPE
from BlackPrince.ues2.blender_surface import coordinates
from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, read, sha
import ues22_live_lab as lab

START = monotonic()
TESTS = ("left","right","roll","depth","shoulder","asymmetric")
RESULTS = {}
CASES = {}
STATE = {"step":"enter","idx":0}


def check(label, okay):
    RESULTS[label] = bool(okay)
    print("UES22_NATIVE",label,bool(okay),flush=True)
    if not okay:
        raise AssertionError(label)


def finish(error=None):
    atomic_json(EVIDENCE/"native.json",{"native":not bpy.app.background,"checks":RESULTS,
        "cases":CASES,"error":error,"scratch":str(lab.session_file.parent),
        "run_id":os.environ["BLACKPRINCE_UES22_RUN"],"publication_sha256":sha(PUBLISHED)})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.18)


def run():
    try:
        if monotonic()-START>130.:
            raise TimeoutError(STATE["step"])
        window = bpy.context.window_manager.windows[0]
        area = next(a for a in window.screen.areas if a.type=="VIEW_3D")
        ui = next(r for r in area.regions if r.type=="UI")
        if ui.active_panel_category!="Black Prince":
            return .2
        view = next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=window,area=area,region=view):
            action = lambda name:bpy.ops.ues22.lab(action=name)
            scene = bpy.context.scene
            args = scene.ues22
            skin = bpy.data.objects["body"]
            garment = bpy.data.objects["cloth1"]
            if STATE["step"]=="enter":
                bpy.context.preferences.view.show_splash=False
                for v in ("PRESS","RELEASE"):
                    window.event_simulate("ESC",v,x=view.x+42,y=view.y+42)
                check("Pinned independently reopened scratch",sha(lab.session_file)==pinned_sources()[LAB])
                check("Arm review opens",action("enter")=={"FINISHED"} and lab.current() is not None)
                check("Exclusive motor",not bpy.ops.ues21.lab.poll() and not bpy.ops.ues20.lab.poll()
                      and not bpy.ops.ues1.control.poll() and not bpy.ops.bp8.command.poll())
                check("Skin, dressed and close-up",action("skin")=={"FINISHED"} and garment.hide_get()
                      and action("dressed")=={"FINISHED"} and not garment.hide_get()
                      and all(action(x)=={"FINISHED"} for x in ("rear","side","front","three_quarter")))
                args.verdict = "PASS"
                check("Unobserved guide cannot be credited",action("record")=={"CANCELLED"})
                args.verdict = "NOT TESTED"
                STATE.update(step="start", initial=coordinates(skin))
            elif STATE["step"]=="start":
                case = TESTS[STATE["idx"]]
                args.case,args.speed = case,.40
                check(f"{case} starts",action("review")=={"FINISHED"})
                STATE.update(step="running",start=coordinates(skin),frames=set(),max_delta=0.,
                             pause="try" if case=="left" else "skip")
            elif STATE["step"]=="running":
                case = TESTS[STATE["idx"]]
                session = lab.current()
                rev = session.motor.state.revision
                STATE["max_delta"] = max(STATE["max_delta"],
                     float(np.linalg.norm(coordinates(skin)-STATE["start"],axis=1).max()))
                STATE["frames"].add(rev)
                if STATE["pause"]=="try" and len(STATE["frames"])>4:
                    check("Pause guide",action("pause")=={"FINISHED"} and session.paused)
                    STATE.update(pause="held",held=rev)
                    return .32
                if STATE["pause"]=="held":
                    check("Paused viewport holds pose",session.motor.state.revision==STATE["held"])
                    check("Resume guide",action("pause")=={"FINISHED"} and not session.paused)
                    STATE["pause"]="done"
                if session.completed is None:
                    return .13
                check(f"{case} visibly changes evaluated mesh",STATE["max_delta"]>.05 and len(STATE["frames"])>=8)
                trace = session.completed["segments"]
                check(f"{case} reaches each segment",all(x["status"]=="reached" for x in trace))
                CASES[case] = {"revisions":len(STATE["frames"]),"peak_vertex_displacement_m":STATE["max_delta"],
                              "terminal_segments":len(trace)}
                if case=="depth":
                    a = coordinates(skin)
                    p = session.motor.state
                    check("Corrective comparison retains pose",action("compare")=={"FINISHED"} and p==session.motor.state)
                    b = coordinates(skin)
                    check("Arm corrective visibly changes skin",float(np.max(abs(a-b)))>.0005
                          and action("compare")=={"FINISHED"})
                    args.side = "left"
                    args.focus = "elbow"
                    action("three_quarter")
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-depth.png"))
                    args.side = "both"
                if case=="shoulder":
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"native-combined.png"))
                    check("Both arm and shoulder goals reached",all(
                          row["anatomy"]["sides"]["left"]["measured_flexion_deg"]>50.
                          for row in trace[-4:]) and trace[-1]["anatomy"]["shoulders"]
                          ["left"]["goal"]["elevation_deg"]<85.)
                args.note = "Automated playback smoke. Owner manual verdict still pending."
                check(f"{case} isolated evidence",action("record")=={"FINISHED"} and
                      read(lab.report)["observations"][-1]["completed_trace"]["case"]==case)
                STATE["idx"] += 1
                STATE["step"] = "finish" if STATE["idx"]==len(TESTS) else "start"
            elif STATE["step"]=="finish":
                check("Bind reset restores evaluated coordinates",action("reset")=={"FINISHED"} and
                      np.max(abs(coordinates(skin)-STATE["initial"]))<2e-7)
                args.verdict = "PASS"
                check("Reset invalidates prior verdict",action("record")=={"CANCELLED"})
                check("Prior Labs restored and temporary shape removed",action("leave")=={"FINISHED"} and
                      bpy.ops.ues21.lab.poll() and bpy.ops.ues20.lab.poll() and bpy.ops.bp8.command.poll()
                      and skin.data.shape_keys.key_blocks.get(SHAPE) is None)
                check("Original scratch bytes preserved",sha(lab.session_file)==pinned_sources()[LAB])
                finish()
                return None
    except Exception:
        finish(traceback.format_exc())
        return None
    return .13


bpy.app.timers.register(run,first_interval=1.4)
