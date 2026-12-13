"""Exercise the published panel and operators on a visible Blender scratch copy."""
from pathlib import Path
from math import radians
from time import monotonic
import traceback

import bpy

from mathutils import Vector
from BlackPrince.ues.anatomy import IDENTITY_Q
from BlackPrince.ues.publication import LAB, atomic_json, pinned_sources, sha
from BlackPrince.ues1.publication import STAGE
import ues1_live_lab as lab

CHECKS = {}
PHASE = 0
START = monotonic()
INITIAL = None
REVISION = None


def check(label, value):
    CHECKS[label] = bool(value)
    if not value:
        raise AssertionError(label)


def done(error=None):
    evidence = {"checks":CHECKS,"error":error,"native":not bpy.app.background,
                "scratch":str(lab.session_file.parent),"feedback":lab.engine().feedback.to_wire()}
    atomic_json(STAGE/"verification/native_lab.json",evidence)
    print("UES1_NATIVE",CHECKS,error,flush=True)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.25)


def run():
    global PHASE, INITIAL, REVISION
    try:
        if monotonic()-START>32:
            raise TimeoutError(f"Native check stalled at phase {PHASE}")
        w = bpy.context.window_manager.windows[0]
        area = next(a for a in w.screen.areas if a.type=="VIEW_3D")
        side = next(r for r in area.regions if r.type=="UI")
        if side.active_panel_category!="Black Prince":
            return .25
        view = next(r for r in area.regions if r.type=="WINDOW")
        with bpy.context.temp_override(window=w,area=area,region=view):
            action = lambda name: bpy.ops.ues1.control(action=name)
            settings = bpy.context.scene.ues1
            engine = lab.engine()
            if PHASE==0:
                check("Native sidebar and confinement",not bpy.app.background and
                      Path(bpy.app.tempdir).is_relative_to(lab.session_file.parent))
                check("Open baseline copy independently",sha(lab.session_file)==pinned_sources()[LAB])
                check("Exclusive entry",action("enter")=={"FINISHED"} and lab.active()
                      and not bpy.ops.bp8.command.poll() and not bpy.ops.ues0.preview.poll())
                check("Registered viewport drag group",bpy.types.GizmoGroup.bl_rna_get_subclass_py("UES1_GGT_targets") is lab.gizmos
                      and lab.gizmos.poll(bpy.context))
                check("Generated demo accepted",action("demo")=={"FINISHED"} and engine.feedback.status=="accepted")
                INITIAL = engine.state
                PHASE = 1
            elif PHASE==1 and engine.feedback.status=="executing" and engine.feedback.progress>.1:
                check("Both generated regions have moved",all(
                    engine.state.joints[k].orientation_xyzw != INITIAL.joints[k].orientation_xyzw
                    for k in ("joint.left_upper_arm","joint.right_upper_leg")))
                bpy.ops.screen.screenshot(filepath=str(STAGE/"verification/native_lab.png"))
                check("Pause request",action("pause")=={"FINISHED"})
                PHASE = 2
            elif PHASE==2 and engine.feedback.status=="paused":
                REVISION = engine.state.revision
                PHASE = 3
            elif PHASE==3:
                check("Paused pose is stationary",engine.state.revision==REVISION)
                check("Native resume",action("resume")=={"FINISHED"} and engine.feedback.status=="accepted")
                PHASE = 4
            elif PHASE==4 and engine.feedback.status=="executing":
                # Same bound RNA properties written by viewport gizmo drag handlers.
                kin = engine.kinematics
                desired = kin.bind()
                for key,values in (("joint.left_upper_arm",(2.9,0.,-2.)),
                                   ("joint.right_upper_leg",(-2.3,0.,2.5))):
                    desired[kin.indices[key]] = [radians(value) for value in values]
                solved,bind = kin.forward(desired),kin.forward(kin.bind())
                for key,prop in ((settings.first,"offset1"),(settings.second,"offset2")):
                    probe = lab.probe(key)
                    setattr(settings,prop,tuple(x-y for x,y in
                            zip(probe.position(solved),probe.position(bind))))
                REVISION = engine.feedback.command_id
                PHASE = 5
            elif PHASE==5 and engine.feedback.command_id!=REVISION:
                check("Live target edit submitted new plan",engine.feedback.status in ("accepted","executing","reached"))
                check("Native motion cancel",action("cancel")=={"FINISHED"})
                PHASE = 6
            elif PHASE==6 and engine.feedback.status in ("cancelled","reached"):
                expected = engine.state.pose.transforms["joint.left_hand"].position_m
                bone = lab.rig().pose.bones[engine.kinematics.anatomy.segments["joint.left_hand"].bone]
                check("Visible bone matches committed pose",(bone.head-Vector(expected)).length<2e-5)
                settings.note = "Automated native smoke, owner verdict pending"
                check("External observation",action("record")=={"FINISHED"} and lab.report.is_file())
                check("Bind reset",action("reset")=={"FINISHED"} and all(
                    j.orientation_xyzw==IDENTITY_Q for j in engine.state.joints.values()))
                check("Legacy controls restored",action("exit")=={"FINISHED"} and not lab.active()
                      and bpy.ops.bp8.command.poll() and bpy.ops.ues0.preview.poll())
                protected = pinned_sources()
                bpy.ops.wm.save_as_mainfile(filepath=str(lab.session_file),check_existing=False)
                check("Save only changes scratch",protected==pinned_sources() and sha(lab.session_file)!=protected[LAB])
                done()
                return None
    except Exception:
        done(traceback.format_exc())
        return None
    return .10


bpy.app.timers.register(run,first_interval=1.5)
