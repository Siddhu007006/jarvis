"""Visible Blender integration with evaluated skin and owner workflow checks."""
from math import radians
from pathlib import Path
from time import monotonic,perf_counter
import traceback

import bpy
import numpy as np

from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, sha
from BlackPrince.ues2.blender_surface import WITNESS,coordinates
from BlackPrince.ues2.publication import EVIDENCE
import ues20_live_lab as lab

START=monotonic()
CHECKS={}
STATE={"index":0,"phase":"enter","metrics":{}}
CASES=("wrist","ankle","cervical","combined","constraint","witness")


def check(label,value):
    CHECKS[label]=bool(value)
    print("UES20_NATIVE",label,bool(value),flush=True)
    if not value:
        raise AssertionError(label)


def done(error=None):
    atomic_json(EVIDENCE/"native.json",{"checks":CHECKS,"error":error,"native":not bpy.app.background,
        "scratch":str(lab.session_file.parent),"metrics":STATE["metrics"]})
    if error:
        print(error,flush=True)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.25)


def run():
    try:
        if monotonic()-START>68.:
            raise TimeoutError(STATE)
        window=bpy.context.window_manager.windows[0]
        area=next(a for a in window.screen.areas if a.type=="VIEW_3D")
        sidebar=next(r for r in area.regions if r.type=="UI")
        if sidebar.active_panel_category!="Black Prince":
            return .2
        view=next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=window,area=area,region=view):
            action=lambda name:bpy.ops.ues20.lab(action=name)
            phase=STATE["phase"]
            if phase=="enter":
                bpy.context.preferences.view.show_splash=False
                for value in ("PRESS","RELEASE"):
                    window.event_simulate("ESC",value,x=view.x+50,y=view.y+50)
                check("Pinned scratch file",sha(lab.session_file)==pinned_sources()[LAB])
                check("Enable existing Lab integration",action("enter")=={"FINISHED"} and lab.active())
                check("One pose authority",not bpy.ops.bp8.command.poll() and not bpy.ops.ues1.control.poll()
                      and not bpy.ops.ues0.preview.poll())
                cloth=bpy.data.objects["cloth1"]
                check("Skin mode hides clothing",action("skin")=={"FINISHED"} and cloth.hide_get()
                      and not bpy.data.objects["body"].hide_get())
                check("Clothing mode hides skin",action("clothing")=={"FINISHED"} and not cloth.hide_get()
                      and bpy.data.objects["body"].hide_get())
                check("Full view restores visibility",action("full")=={"FINISHED"} and not cloth.hide_get())
                STATE["phase"]="start"
            elif phase=="start":
                key=CASES[STATE["index"]]
                bpy.context.scene.ues20.test=key
                check("Start "+key,action("review")=={"FINISHED"})
                STATE.update(phase="running",max_delta=0.,sample_count=0,frames=set(),
                             pre={k:tuple(v.rotation_quaternion) for k,v in lab.rig().pose.bones.items()})
            elif phase=="running":
                key=CASES[STATE["index"]]
                engine=lab.engine()
                selected=lab.profiles[bpy.context.scene.ues20.profile]
                start=perf_counter()
                sample=lab.measure(selected)
                sample["sample_ms"]=(perf_counter()-start)*1000
                STATE["sample_count"]+=1
                STATE["frames"].add(engine.state.revision)
                if sample["max_displacement_m"]>=STATE["max_delta"]:
                    STATE["peak"],STATE["max_delta"]=sample,sample["max_displacement_m"]
                if engine.active or lab.queued():
                    return .10
                sample=STATE["peak"]
                sample["distinct_pose_revisions"]=len(STATE["frames"])
                sample["sample_count"]=STATE["sample_count"]
                sample["motor_feedback"]=engine.feedback.to_wire()
                if key in ("combined","witness"):
                    start=perf_counter()
                    sample["orthographic_patch_silhouettes"]=lab.measure(selected,deep=True)["orthographic_patch_silhouettes"]
                    sample["deep_measurement_ms"]=(perf_counter()-start)*1000
                    check("Read orthographic patch coverage "+key,
                          all(0.<v["iou"]<1. for v in sample["orthographic_patch_silhouettes"]["views"].values()))
                STATE["metrics"][key]=sample
                if key=="constraint":
                    check("Compiled anatomical command obeyed motor plane",engine.feedback.status=="unreachable"
                          and "diagnostic obstacle" in engine.feedback.reason and STATE["max_delta"]<1e-6)
                else:
                    check("Visible evaluated movement "+key,STATE["max_delta"]>.001 and len(STATE["frames"])>=4
                          and engine.feedback.status=="reached")
                if key=="witness":
                    witness=lab.witness()
                    body=bpy.data.objects["body"]
                    on=coordinates(body)
                    check("Pose driven witness weight",abs(witness.key.value-1.)<1e-5)
                    witness.key.value=0.
                    bpy.context.view_layer.update()
                    off=coordinates(body)
                    change=np.linalg.norm(on-off,axis=1)
                    support=set(int(v) for v in np.flatnonzero(change>2e-7))
                    sample["corrective"]={"supported":len(witness.support),"affected":len(support),
                                         "max_effect_m":float(change.max())}
                    check("Localized reversible corrective",bool(support) and support<=set(witness.support)
                          and 0.<float(change.max())<=.00065)
                    check("Off toggle removes scratch shape",action("witness")=={"FINISHED"}
                          and body.data.shape_keys.key_blocks.get(WITNESS) is None)
                    check("On toggle drives already posed wrist",action("witness")=={"FINISHED"}
                          and abs(lab.witness().key.value-1.)<1e-5 and
                          float(np.linalg.norm(coordinates(body)-off,axis=1).max())>.0001)
                if key in ("combined","witness"):
                    bpy.ops.screen.screenshot(filepath=str(EVIDENCE/f"{key}.png"))
                state=bpy.context.scene.ues20
                state.verdict="NOT TESTED"
                state.note="Automated smoke. Owner review remains separate."
                check("Record isolated note "+key,action("record")=={"FINISHED"} and lab.report.is_file())
                if STATE["index"]+1==len(CASES):
                    check("Axes overlay drew",lab.draws()>0)
                    check("Return to bind",action("reset")=={"FINISHED"}
                          and lab.engine().state.pose.transforms==lab.anatomy.fk())
                    check("Restore legacy and remove scratch witness",action("leave")=={"FINISHED"}
                          and bpy.ops.ues1.control.poll() and bpy.ops.bp8.command.poll()
                          and bpy.data.objects["body"].data.shape_keys.key_blocks.get(WITNESS) is None)
                    expected=pinned_sources()
                    bpy.ops.wm.save_as_mainfile(filepath=str(lab.session_file),check_existing=False)
                    check("Save confined to scratch",pinned_sources()==expected and sha(lab.session_file)!=expected[LAB])
                    done()
                    return None
                STATE["index"]+=1
                STATE["phase"]="start"
    except Exception:
        done(traceback.format_exc())
        return None
    return .10


bpy.app.timers.register(run,first_interval=1.45)
