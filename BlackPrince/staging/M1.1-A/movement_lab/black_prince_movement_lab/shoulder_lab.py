"""Owner shoulder review using the existing Black Prince sidebar."""
import json
import time

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
from mathutils import Vector

from .structural_shoulder import MAX_ELEVATION, Structure, drive

CACHE={}
PLAYING={}
HIDDEN={}
PLANES={"forward":0.,"intermediate":44.,"lateral":90.}
CASES=[(f"{side}_{plane}",f"{title} {plane} sweep","")
       for side,title in (("L","Left"),("R","Right"),("B","Bilateral")) for plane in PLANES]+[
           ("rotation","Raised-arm rotation",""),("asymmetric","Asymmetric combined pose",""),("manual","Manual pose","")]


def matching(context):
    from . import usable
    return (context and usable(context.scene) and context.scene.bp8_state.body_region=="upper_limbs"
            and context.scene.bp8_state.review_view=="SHOULDER_A")


def adapter(context):
    from . import motion
    scene=context.scene.as_pointer()
    if scene not in CACHE:
        CACHE.clear()
        CACHE[scene]=Structure(motion(context))
    return CACHE[scene]


def hide(view_layer, enabled):
    token=bpy.context.scene.as_pointer()
    if enabled and token not in HIDDEN:
        HIDDEN[token]={o.name:o.hide_get(view_layer=view_layer) for o in bpy.context.scene.objects
                       if o.type=="MESH" and o.name!="body"}
        for name in HIDDEN[token]:
            bpy.data.objects[name].hide_set(True,view_layer=view_layer)
    elif not enabled:
        for name,previous in HIDDEN.pop(token,{}).items():
            guy=bpy.data.objects.get(name)
            if guy:
                guy.hide_set(previous,view_layer=view_layer)


def stop(context):
    PLAYING.pop(context.scene.as_pointer(),None)


def leave(context):
    token=context.scene.as_pointer()
    stop(context)
    hide(context.view_layer,False)
    if token in CACHE:
        CACHE[token].disable()
    context.scene.m1a_state.active=False


def request(state):
    return {s:tuple(getattr(state,f"{s}_{key}") for key in ("elevation","plane","roll")) for s in ("L","R")}


def bind_original(context):
    scene=context.scene
    m=adapter(context).motion
    rig,mesh,shape=m.rig,m.body,m.body.data.shape_keys
    arm_action, material_action=(bpy.data.actions[n] for n in scene["bp8_approval_actions"])
    for owner,action in ((rig,arm_action),(mesh,material_action),(shape,material_action)):
        anim=owner.animation_data_create()
        anim.action=action
        anim.action_slot=next(slot for slot in action.slots if slot.target_id_type==owner.id_type)
    scene.frame_set(1)
    bpy.context.view_layer.update()


def initialize(context):
    from . import detach, _RUNTIME
    from . import motor_lab
    _RUNTIME.pop(context.scene.as_pointer(),None)
    motor_lab.reset(context)
    bind_original(context)
    detach(context)
    context.scene.bp8_state.manual=False
    context.scene.m1a_state.active=True


def apply(context):
    state=context.scene.m1a_state
    if not state.active:
        initialize(context)
    current=adapter(context)
    result=drive(current.motion,current,request(state),mix=0. if state.before else 1.,
                 weld=not state.before)
    state.actual_l=result["L"]["elevation_deg"]
    state.actual_r=result["R"]["elevation_deg"]
    state.maximum_l=result["L"]["maximum_bind_offset_mm"]
    state.maximum_r=result["R"]["maximum_bind_offset_mm"]
    hide(context.view_layer,state.skin)


def control_changed(state,context):
    if matching(context) and not state.batch:
        stop(context)
        apply(context)


def selected_changed(state,context):
    if not matching(context):
        return
    from . import verification_root
    path=verification_root(context.scene)/"shoulder_manual.json"
    try:
        entry=json.loads(path.read_text(encoding="utf-8"))["results"].get(state.case,{})
    except (KeyError,OSError,ValueError):
        entry={}
    state.verdict=entry.get("verdict","NOT TESTED")
    state.note=entry.get("observation","")


class ShoulderState(bpy.types.PropertyGroup):
    active: BoolProperty(default=False,options={"SKIP_SAVE"})
    batch: BoolProperty(default=False,options={"SKIP_SAVE"})
    skin: BoolProperty(name="Isolate skin",update=control_changed)
    before: BoolProperty(name="Same pose without correction",update=control_changed)
    case: EnumProperty(name="Review case",items=CASES,update=selected_changed)
    close_side: EnumProperty(name="Camera",items=[("L","Left",""),("R","Right",""),("B","Both","")],default="L")
    actual_l: FloatProperty()
    actual_r: FloatProperty()
    maximum_l: FloatProperty()
    maximum_r: FloatProperty()
    verdict: EnumProperty(name="Owner result",items=[("NOT TESTED","Not tested",""),("PASS","Pass",""),("FAIL","Fail","")])
    note: StringProperty(name="Observation",maxlen=2000)


for side in ("L","R"):
    for key,label,minimum,maximum,default in (
        ("elevation","Elevation",0.,MAX_ELEVATION,0.),("plane","Plane (0 forward, 90 lateral)",0.,90.,90.),
        ("roll","Axial rotation",-35.,40.,0.)):
        ShoulderState.__annotations__[f"{side}_{key}"]=FloatProperty(
            name=label,min=minimum,max=maximum,default=default,precision=1,update=control_changed)


def set_values(state,values):
    state.batch=True
    try:
        for side,(elev,plane,roll) in values.items():
            for key,value in (("elevation",elev),("plane",plane),("roll",roll)):
                setattr(state,f"{side}_{key}",value)
    finally:
        state.batch=False


def sweep_controls(case,f):
    f=min(1.,max(0.,f))
    reached=1-abs(2*f-1)
    if case=="rotation":
        return {s:(150.,38.,-30.+64.*reached) for s in ("L","R")}
    if case=="asymmetric":
        return {"L":(MAX_ELEVATION*reached,15.+54.*reached,16.*reached),
                "R":(120.*reached,82.-48.*reached,-11.*reached)}
    side,plane=case.split("_")
    return {s:(MAX_ELEVATION*reached if s==side or side=="B" else 0.,PLANES[plane],0.) for s in ("L","R")}


def tick():
    context=bpy.context
    scene=context.scene
    if not scene or not matching(context):
        PLAYING.clear()
        return None
    token=scene.as_pointer()
    if token not in PLAYING:
        return None
    started,case=PLAYING[token]
    f=min(1.,(time.monotonic()-started)/8.)
    try:
        set_values(scene.m1a_state,sweep_controls(case,f))
        apply(context)
    except (RuntimeError,ValueError):
        stop(context)
        raise
    if f==1:
        stop(context)
        return None
    return .033


VIEWS={"Front":(0,-1,0),"Rear":(0,1,0),"Side":(1,0,0),"Three-quarter":(.72,-1,.10)}


def view(context,label):
    scene=context.scene
    state=scene.m1a_state
    side=state.close_side
    area=context.area
    space=area.spaces.active
    actor=adapter(context).motion
    direction=Vector(VIEWS[label])
    if side=="R":
        direction.x*=-1
    names=("L","R") if side=="B" else (side,)
    target=sum((actor.rig.matrix_world@actor.bones[f"arm_Upper_{s}"].head for s in names),Vector())/len(names)
    rv=space.region_3d
    rv.view_location=target+Vector((0,-.012,-.014))
    rv.view_distance=.64 if side=="B" else .32
    rv.view_rotation=(-direction).to_track_quat("-Z","Y")
    rv.view_perspective="ORTHO"
    area.tag_redraw()


def record(context):
    from . import binding, verification_root
    scene=context.scene
    state=scene.m1a_state
    if not state.active or state.before or scene.as_pointer() in PLAYING:
        raise ValueError("Pause the corrected pose before recording a result")
    storage=verification_root(scene)/"shoulder_manual.json"
    entry=json.loads(storage.read_text(encoding="utf-8")) if storage.is_file() else {"results":{}}
    identity=binding(scene)
    if any(entry.get(name,identity[name])!=identity[name] for name in ("master","lab")):
        raise ValueError("Owner report belongs to a different candidate")
    entry.update(master=identity["master"],lab=identity["lab"])
    measured={"L":state.actual_l,"R":state.actual_r}
    entry["results"][state.case]={"verdict":state.verdict,"observation":state.note,
        "requested":request(state),"measured_elevation":measured,"skin_only":state.skin,"view_side":state.close_side}
    tmp=storage.with_suffix(".tmp")
    tmp.write_text(json.dumps(entry,indent=2),encoding="utf-8")
    tmp.replace(storage)


class ShoulderCommand(bpy.types.Operator):
    bl_idname="bp8.shoulder_a"
    bl_label="Structural shoulder review command"
    command: StringProperty()

    @classmethod
    def poll(cls,context):
        return bool(matching(context))

    def execute(self,context):
        scene=context.scene
        state=scene.m1a_state
        cmd=self.command
        try:
            if cmd=="play":
                if state.case=="manual":
                    raise ValueError("Select a sweep first")
                PLAYING[scene.as_pointer()]=(time.monotonic(),state.case)
                if not bpy.app.timers.is_registered(tick):
                    bpy.app.timers.register(tick,first_interval=.01)
            elif cmd=="pause":
                stop(context)
            elif cmd=="peak":
                stop(context)
                if state.case!="manual":
                    set_values(state,sweep_controls(state.case,.5))
                apply(context)
            elif cmd=="reset":
                leave(context)
                state.batch=True
                try:
                    state.skin=False
                    state.before=False
                finally:
                    state.batch=False
                set_values(state,{s:(0.,90.,0.) for s in ("L","R")})
                state.actual_l=state.actual_r=state.maximum_l=state.maximum_r=0.
                bind_original(context)
            elif cmd=="record":
                record(context)
                self.report({"INFO"},"Shoulder review saved")
            elif cmd.startswith("view:"):
                view(context,cmd[5:])
            else:
                return {"CANCELLED"}
        except (RuntimeError, ValueError, OSError, KeyError) as e:
            self.report({"ERROR"},str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


def button(layout,label,command):
    layout.operator(ShoulderCommand.bl_idname,text=label).command=command


def draw(layout,context):
    state=context.scene.m1a_state
    box=layout.box()
    box.prop(state,"case")
    row=box.row(align=True)
    for label,command in (("Play sweep","play"),("Pause","pause"),("Peak","peak"),("R6 neutral","reset")):
        button(row,label,command)
    box.prop(state,"skin")
    box.prop(state,"before")
    row=box.row(align=True)
    for label in VIEWS:
        button(row,label,"view:"+label)
    box.prop(state,"close_side",expand=True)
    for side,label in (("L","Left"),("R","Right")):
        joint=layout.box()
        joint.label(text=label)
        for key in ("elevation","plane","roll"):
            joint.prop(state,f"{side}_{key}",slider=True)
    if state.active:
        layout.label(text=f"Measured elevation  L {state.actual_l:.1f} / R {state.actual_r:.1f} deg")
    review=layout.box()
    review.prop(state,"verdict")
    review.prop(state,"note")
    button(review,"Save owner review","record")


def register():
    bpy.utils.register_class(ShoulderState)
    bpy.utils.register_class(ShoulderCommand)
    bpy.types.Scene.m1a_state=PointerProperty(type=ShoulderState)


def unregister():
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    PLAYING.clear()
    CACHE.clear()
    HIDDEN.clear()
    del bpy.types.Scene.m1a_state
    bpy.utils.unregister_class(ShoulderCommand)
    bpy.utils.unregister_class(ShoulderState)
