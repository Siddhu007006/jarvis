"""Elbow and wrist owner review on the existing Black Prince Movement Lab."""
import json
import time

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, PointerProperty, StringProperty
from mathutils import Vector

from .distal import DistalController
from .distal_cases import CASES, sweep
from .distal_contract import LABELS, LIMITS, NEUTRAL
from .motor_contract import Command

CONTROLLERS={}
PLAYING={}
LAST={}
HIDDEN={}
CASE_INFO={name:(label, focus) for name,label,focus in CASES}
STANCE={s:{"abd":48.,"flex":21.,"elbow":15.} for s in ("L","R")}


def usable_panel(context):
    from . import usable
    return (context and usable(context.scene) and context.scene.bp8_state.body_region=="upper_limbs"
            and context.scene.bp8_state.upper_lab_mode=="DISTAL")


def ctrl(context):
    from . import motion
    key=context.scene.as_pointer()
    if key not in CONTROLLERS:
        CONTROLLERS.clear()
        CONTROLLERS[key]=DistalController(motion(context))
    return CONTROLLERS[key]


def skin_only(context, enabled):
    scene=context.scene
    token=scene.as_pointer()
    if enabled and token not in HIDDEN:
        HIDDEN[token]={o.name:o.hide_get(view_layer=context.view_layer) for o in scene.objects if o.type=="MESH" and o.name!="body"}
        for name in HIDDEN[token]:
            bpy.data.objects[name].hide_set(True,view_layer=context.view_layer)
    elif not enabled:
        for name,value in HIDDEN.pop(token,{}).items():
            obj=bpy.data.objects.get(name)
            if obj:
                obj.hide_set(value,view_layer=context.view_layer)


def stop(context):
    PLAYING.pop(context.scene.as_pointer(),None)


def leave(context):
    token=context.scene.as_pointer()
    stop(context)
    skin_only(context,False)
    if token in CONTROLLERS:
        CONTROLLERS[token].disable()
    LAST.pop(token,None)
    context.scene.distal_state.active=False


def source_neutral(context):
    scene=context.scene
    motion=ctrl(context).motion
    arms,shapes=(bpy.data.actions[n] for n in scene["bp8_approval_actions"])
    for owner,action in ((motion.rig,arms),(motion.body,shapes),(motion.body.data.shape_keys,shapes)):
        ad=owner.animation_data_create()
        ad.action=action
        ad.action_slot=next(slot for slot in action.slots if slot.target_id_type==owner.id_type)
    scene.frame_set(1)
    bpy.context.view_layer.update()


def initialize(context):
    from . import detach, _RUNTIME
    scene=context.scene
    _RUNTIME.pop(scene.as_pointer(),None)
    ctrl(context).disable()
    detach(context)
    # Existing BP8 inspection configuration. The distal command never writes a shoulder channel.
    ctrl(context).motion.apply(STANCE)
    scene.bp8_state.manual=False
    scene.distal_state.active=True


def values(state):
    return {s:{k:getattr(state,f"{s}_{k}") for k in LIMITS} for s in ("L","R")}


def set_values(state, joints):
    state.batch=True
    try:
        for side,angles in joints.items():
            for joint,val in angles.items():
                setattr(state,f"{side}_{joint}",val)
    finally:
        state.batch=False


def report_file(context):
    from . import verification_root
    return verification_root(context.scene)/"distal_manual.json"


def record_key(state):
    return f"{state.case}:{state.side}"


def load_review(state,context):
    if not usable_panel(context):
        return
    path=report_file(context)
    try:
        row=json.loads(path.read_text(encoding="utf-8"))["results"].get(record_key(state),{})
    except (OSError,ValueError,KeyError):
        row={}
    state.verdict=row.get("verdict","NOT TESTED")
    state.note=row.get("observation","")
    if state.case in CASE_INFO:
        state.focus=CASE_INFO[state.case][1]


def drive(context, target=False):
    state=context.scene.distal_state
    if not state.active:
        initialize(context)
    send=Command(joints=values(state),wrist_targets={state.focus_side:tuple(state.target)} if target else {})
    solved=ctrl(context).execute(send,correct=not state.before)
    if target:
        set_values(state,{s:data["joint_values_deg"] for s,data in solved["sides"].items()})
    LAST[context.scene.as_pointer()]={
        "feedback":solved,"request":{s:dict(v) for s,v in send.joints.items()},
        "target":send.wrist_targets,"key":record_key(state),
    }
    skin_only(context,state.skin)
    return solved


def changed(state,context):
    if usable_panel(context) and not state.batch:
        stop(context)
        drive(context)


class DistalState(bpy.types.PropertyGroup):
    active: BoolProperty(default=False,options={"SKIP_SAVE"})
    batch: BoolProperty(default=False,options={"SKIP_SAVE"})
    skin: BoolProperty(name="Isolate skin",update=changed)
    before: BoolProperty(name="Same bones without skin correction",update=changed)
    side: EnumProperty(name="Sweep side",items=[("L","Left",""),("R","Right",""),("B","Both","")],
                       default="B",update=load_review)
    case: EnumProperty(name="Movement",items=[(key,label,"") for key,label,_ in CASES],update=load_review)
    focus_side: EnumProperty(name="Camera and target side",items=[("L","Left",""),("R","Right","")])
    focus: EnumProperty(name="Close-up",items=[("elbow","Elbow",""),("shaft","Forearm",""),("wrist","Wrist","")])
    target: FloatVectorProperty(name="Wrist target (world metres)",size=3,default=(.32,-.25,1.15),
                                min=-4,max=4,precision=3)
    verdict: EnumProperty(name="Owner verdict",items=[("NOT TESTED","Not tested",""),("PASS","Pass",""),("FAIL","Fail","")])
    note: StringProperty(name="Observation",maxlen=2000)


for side in ("L","R"):
    for key,(lo,hi) in LIMITS.items():
        DistalState.__annotations__[f"{side}_{key}"]=FloatProperty(
            name=LABELS[key],default=NEUTRAL[key],min=lo,max=hi,precision=1,update=changed)


def tick():
    context=bpy.context
    if not usable_panel(context):
        PLAYING.clear()
        return None
    scene=context.scene
    token=scene.as_pointer()
    entry=PLAYING.get(token)
    if entry is None:
        return None
    started,case,sides=entry
    t=min(1.,(time.monotonic()-started)/8.)
    try:
        set_values(scene.distal_state,sweep(case,sides,t))
        drive(context)
    except (RuntimeError,ValueError,KeyError):
        stop(context)
        raise
    if t>=1.:
        stop(context)
        return None
    return .032


def view(context, angle):
    state=context.scene.distal_state
    arm=ctrl(context).limbs[state.focus_side]
    rig=arm.rig.matrix_world
    elbow=rig@arm.lower.head
    wrist=rig@arm.hand.head
    focus={"elbow":elbow,"shaft":elbow.lerp(wrist,.55),"wrist":wrist}[state.focus]
    side=1 if state.focus_side=="L" else -1
    offset={"Front":(0,-1,0),"Rear":(0,1,0),"Side":(side,0,.10),"3/4":(.72*side,-1,.24)}[angle]
    space=context.area.spaces.active.region_3d
    space.view_location=focus
    space.view_distance=.29 if state.focus!="shaft" else .43
    space.view_rotation=(-Vector(offset)).to_track_quat("-Z","Y")
    space.view_perspective="ORTHO"
    context.area.tag_redraw()


def store_review(context):
    from . import binding
    scene=context.scene
    state=scene.distal_state
    observed=LAST.get(scene.as_pointer())
    if not observed or observed["key"]!=record_key(state) or state.before or scene.as_pointer() in PLAYING:
        raise ValueError("Pause the corrected movement before saving its review")
    path=report_file(context)
    report=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"results":{}}
    expected=binding(scene)
    if any(report.get(k,expected[k])!=expected[k] for k in ("master","lab")):
        raise ValueError("Owner report has a different candidate hash")
    report.update(master=expected["master"],lab=expected["lab"])
    report["results"][record_key(state)]={**observed,"verdict":state.verdict,"observation":state.note,
                                         "view":{"side":state.focus_side,"focus":state.focus,"skin":state.skin}}
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,indent=2),encoding="utf-8")
    tmp.replace(path)


class DistalCommand(bpy.types.Operator):
    bl_idname="bp8.distal"
    bl_label="Black Prince distal movement review"
    command: StringProperty()

    @classmethod
    def poll(cls,context):
        return bool(usable_panel(context))

    def execute(self,context):
        state=context.scene.distal_state
        command=self.command
        try:
            if command=="play":
                if state.case=="manual":
                    raise ValueError("Select a sweep")
                PLAYING[context.scene.as_pointer()]=(time.monotonic(),state.case,state.side)
                if not bpy.app.timers.is_registered(tick):
                    bpy.app.timers.register(tick,first_interval=.01)
            elif command=="pause":
                stop(context)
            elif command=="pose":
                stop(context)
                if state.case!="manual":
                    phase=.5 if state.case in {"elbow","repeat","asymmetric"} else .25
                    set_values(state,sweep(state.case,state.side,phase))
                drive(context)
            elif command=="target":
                stop(context)
                state.case="manual"
                state.side=state.focus_side
                drive(context,target=True)
            elif command=="capture_target":
                if not state.active:
                    drive(context)
                world=ctrl(context).limbs[state.focus_side].feedback()["wrist_m"]
                state.target=world
            elif command=="reset":
                leave(context)
                state.batch=True
                try:
                    state.skin=state.before=False
                finally:
                    state.batch=False
                set_values(state,{s:NEUTRAL for s in ("L","R")})
                source_neutral(context)
            elif command.startswith("view:"):
                view(context,command[5:])
            elif command=="record":
                store_review(context)
                self.report({"INFO"},"Distal owner review saved")
            else:
                return {"CANCELLED"}
        except (RuntimeError,OSError,ValueError,KeyError) as e:
            self.report({"ERROR"},str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


def button(layout,label,command):
    layout.operator(DistalCommand.bl_idname,text=label).command=command


def draw(layout,context):
    state=context.scene.distal_state
    box=layout.box()
    box.prop(state,"case")
    box.prop(state,"side",expand=True)
    row=box.row(align=True)
    for label,command in (("Play","play"),("Pause","pause"),("Inspect pose","pose"),("R6 neutral","reset")):
        button(row,label,command)
    box.prop(state,"before")
    box.prop(state,"skin")
    viewrow=box.row(align=True)
    for v in ("Front","Rear","Side","3/4"):
        button(viewrow,v,"view:"+v)
    box.prop(state,"focus")
    box.prop(state,"focus_side",expand=True)
    for side,label in (("L","Left"),("R","Right")):
        joint=layout.box()
        joint.label(text=label)
        for key in LIMITS:
            joint.prop(state,f"{side}_{key}",slider=True)
    target=layout.box()
    target.prop(state,"target")
    row=target.row(align=True)
    button(row,"Use current wrist","capture_target")
    button(row,"Solve wrist","target")
    feedback=LAST.get(context.scene.as_pointer())
    if feedback:
        data=feedback["feedback"]
        target.label(text="Result  "+data["status"].replace("_"," ").title())
        for s,err in data["target_errors_mm"].items():
            target.label(text=f"{s} wrist target error  {err:.1f} mm")
        for s,pose in data["sides"].items():
            target.label(text=f"{s} measured elbow {pose['elbow_measured_deg']:.1f} / rotation {pose['pronation_measured_deg']:.1f}")
    review=layout.box()
    review.prop(state,"verdict")
    review.prop(state,"note")
    button(review,"Save owner review","record")


def register():
    bpy.utils.register_class(DistalState)
    bpy.utils.register_class(DistalCommand)
    bpy.types.Scene.distal_state=PointerProperty(type=DistalState)


def unregister():
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    PLAYING.clear()
    CONTROLLERS.clear()
    LAST.clear()
    HIDDEN.clear()
    del bpy.types.Scene.distal_state
    bpy.utils.unregister_class(DistalCommand)
    bpy.utils.unregister_class(DistalState)
