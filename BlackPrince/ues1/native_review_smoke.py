"""Verify the guided controls and real Blender gizmo event path on a scratch Lab."""
from pathlib import Path
from time import monotonic
import traceback

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, read, sha
from BlackPrince.ues1.publication import EVIDENCE
from BlackPrince.ues1.review import CASES
import ues1_live_lab as lab

CHECKS = {}
DEMOS = {}
SETUP = {}
START = monotonic()


def check(label,value):
    CHECKS[label] = bool(value)
    print("UES1_REVIEW_CHECK",label,value,flush=True)
    if not value:
        raise AssertionError(label)


def done(error=None):
    atomic_json(EVIDENCE/"native_lab.json",{"checks":CHECKS,"error":error,
        "native":not bpy.app.background,"scratch":str(lab.session_file.parent),
        "demos":DEMOS,"pointer":SETUP.get("pointer")})
    print("UES1_REVIEW_NATIVE",CHECKS,error,flush=True)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.25)
    return None


def event(window,kind,value,x,y):
    window.event_simulate(kind,value,x=x,y=y)


def run():
    try:
        if monotonic()-START>53:
            raise TimeoutError(f"Smoke timeout in {SETUP.get('phase')}")
        window = bpy.context.window_manager.windows[0]
        area = next(a for a in window.screen.areas if a.type=="VIEW_3D")
        sidebar = next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince":
            return .20
        view = next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=window,area=area,region=view):
            action = lambda name: bpy.ops.ues1.control(action=name)
            settings = bpy.context.scene.ues1
            engine = lab.engine()
            phase = SETUP.get("phase","enter")
            if phase=="enter":
                check("Native window and disposable copy",not bpy.app.background and
                      sha(lab.session_file)==pinned_sources()[LAB] and
                      Path(bpy.app.tempdir).is_relative_to(lab.session_file.parent))
                # Dismiss scratch Blender first-run splash without affecting preferences outside the session.
                bpy.context.preferences.view.show_splash = False
                event(window,"ESC","PRESS",view.x+50,view.y+50)
                event(window,"ESC","RELEASE",view.x+50,view.y+50)
                check("Enable review and preserve single ownership",action("enter")=={"FINISHED"}
                      and not bpy.ops.ues0.preview.poll() and not bpy.ops.bp8.command.poll())
                action("frame")
                bpy.ops.view3d.view_axis(type="FRONT")
                SETUP["phase"] = "hover"
                return .55
            if phase=="hover":
                check("Diagnostic bounds actually drew",lab.bounds_enabled() and lab.bounds_drawn()>0)
                target = lab.rig().matrix_world @ Vector(lab.probe(settings.first).position(engine.state.pose.transforms))
                pixel = location_3d_to_region_2d(view,area.spaces.active.region_3d,target)
                check("Target projects into viewport",pixel is not None and 20<pixel.x<view.width-170)
                x,y = round(pixel.x+view.x),round(pixel.y+view.y)
                SETUP["pointer"] = [x,y]
                SETUP["offset"] = tuple(settings.offset1)
                event(window,"MOUSEMOVE","NOTHING",x,y)
                SETUP["phase"] = "press"
            elif phase=="press":
                event(window,"LEFTMOUSE","PRESS",*SETUP["pointer"])
                SETUP["phase"] = "drag"
            elif phase=="drag":
                x,y = SETUP["pointer"]
                event(window,"MOUSEMOVE","NOTHING",x+115,y+5)
                SETUP["phase"] = "release"
            elif phase=="release":
                x,y = SETUP["pointer"]
                event(window,"LEFTMOUSE","RELEASE",x+115,y+5)
                SETUP["phase"] = "drag_feedback"
                return .40
            elif phase=="drag_feedback":
                check("Window mouse events changed the target",tuple(settings.offset1)!=SETUP["offset"])
                check("Drag gets rejection feedback without moving the body",
                      lab.reachability()=="Rejected" and engine.state.revision==1)
                bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"drag_rejection.png"))
                settings.both = True
                settings.second = "joint.right_foot"
                check("Combined verified-target button",action("verified")=={"FINISHED"}
                      and lab.reachability()=="Reachable")
                action("frame")
                SETUP["phase"] = "pair"
            elif phase=="pair" and not engine.active:
                check("Verified pair reached through UI",engine.feedback.status=="reached"
                      and len(engine.feedback.residuals)==2 and all(r.reached for r in engine.feedback.residuals))
                bpy.ops.screen.screenshot(filepath=str(EVIDENCE/"verified_pair.png"))
                SETUP.update(phase="next_case",index=0)
            elif phase=="next_case":
                index = SETUP["index"]
                settings.review_case = CASES[index].key
                settings.slow = index==0
                SETUP["demo_start"] = monotonic()
                check("Run "+CASES[index].key, action("case")=={"FINISHED"})
                SETUP["phase"] = "watch_case"
            elif phase=="watch_case" and lab.guide().status!="running":
                demo = lab.guide()
                check("Complete "+demo.case.key,demo.status=="complete")
                DEMOS[demo.case.key] = demo.events
                if settings.slow:
                    check("Slow clock stretched real playback",(monotonic()-SETUP["demo_start"]) > demo.elapsed*2.4)
                current = settings.review_case
                verdict = "FAIL" if SETUP["index"]==2 else "PASS"
                settings.note = "Automated native smoke. No owner approval."
                check("Persist individual "+current,action(verdict)=={"FINISHED"}
                      and lab.ratings[current]==verdict)
                row = read(lab.report)["observations"][-1]
                check("Separate automated and owner data "+current,row["case"]==current
                      and row["verdict"]==verdict and row["automated_demo"]=="complete")
                index = SETUP["index"] + 1
                if index<len(CASES):
                    check("Guided step advances "+current,settings.review_case==CASES[index].key)
                    SETUP.update(phase="next_case",index=index)
                else:
                    SETUP["phase"] = "exit"
            elif phase=="exit":
                check("All seven case traces saved",len(DEMOS)==7 and len(read(lab.report)["observations"])==7)
                check("Legacy controls restored",action("exit")=={"FINISHED"} and not lab.active()
                      and not lab.bounds_enabled() and bpy.ops.bp8.command.poll() and bpy.ops.ues0.preview.poll())
                expected = pinned_sources()
                bpy.ops.wm.save_as_mainfile(filepath=str(lab.session_file),check_existing=False)
                check("Save remains confined",sha(lab.session_file)!=expected[LAB] and pinned_sources()==expected)
                return done()
    except Exception:
        return done(traceback.format_exc())
    return .095


bpy.app.timers.register(run,first_interval=1.4)
