"""Experimental anatomical controls in the existing disposable Movement Lab."""
from math import degrees, radians
import os
from pathlib import Path
from random import Random
import runpy
import sys
from time import monotonic, perf_counter
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatVectorProperty, PointerProperty, StringProperty
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Quaternion, Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"movement_lab")]
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, read, sha
from BlackPrince.ues1.kinematics import Plane, Probe
from BlackPrince.ues2.anatomical import AnatomicalMove, feedback, requested, sweep, templates
from BlackPrince.ues2.blender_surface import Patch, Witness
from BlackPrince.ues2.publication import EVIDENCE, PUBLISHED

LEGACY = runpy.run_path(str(ROOT/"ues1/lab.py"),run_name="ues20_existing_lab")
ANATOMY = load_anatomy()
PROFILES = templates(ANATOMY)
INVENTORY = read(EVIDENCE/"inventory.json")
REGIONS = [(key,row["label"],"") for key,row in INVENTORY["regions"].items()]
OPTIONS = {area:[(key,p.label,"Experimental diagnostic") for key,p in PROFILES.items() if p.region==area]
           for area,_,_ in REGIONS}
NONE = [("none","Inspection only","No experimental profile in this region")]
REVIEW = (
    ("wrist","Wrist two-axis sweep","Left wrist flexion and radial deviation"),
    ("ankle","Ankle sweep","Ankle dorsiflexion and plantarflexion"),
    ("cervical","Cervical coupling","Neck flexion and bounded head follow"),
    ("combined","Bilateral wrist objectives","Left and right mirror-equivalent goals"),
    ("constraint","Blocked diagnostic plane","The motor refuses the proposed path"),
    ("witness","Corrective transport witness","Compare an opt-in scratch skin correction"),
)
OUTPUT = Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues20-{uuid4().hex}.json"
ACTIVE = False
ENGINE = None
OWNER = LEGACY["OWNER"]
QUEUED = []
PATCHES = {}
WITNESS = None
HIDDEN = {}
OVERLAY = None
PREV = 0.
REVISION = -1
STATUS = ""
ACTIVE_CHAIN = None
LAST_MEASURE = None
DRAWS = 0


def select_profile(settings,context):
    settings.profile = (OPTIONS[settings.region] or NONE)[0][0]
    settings.channels = (0.,0.,0.)


def profile_items(settings, _):
    return OPTIONS[settings.region] or NONE


class UiState(bpy.types.PropertyGroup):
    region: EnumProperty(items=REGIONS,name="Region",default="hand",update=select_profile)
    profile: EnumProperty(items=profile_items,name="Joint profile")
    channels: FloatVectorProperty(name="Angle target",size=3,min=-4.,max=4.,precision=1)
    axes: BoolProperty(name="Axes and active arc",default=True)
    test: EnumProperty(name="Guided case",items=REVIEW)
    note: StringProperty(name="Observation",maxlen=512)
    verdict: EnumProperty(name="Owner verdict",items=[(v,v.title(),"") for v in ("PASS","FAIL","NOT TESTED")],
                          default="NOT TESTED")


def profile(context):
    p = PROFILES.get(context.scene.ues20.profile)
    if p is None:
        raise ValueError("This region is inspection only")
    return p


def session():
    return LEGACY["session"]()


def rig():
    return LEGACY["BASE"]["rig"]()


def redraw():
    LEGACY["redraw"]()


def position_profile(context,p):
    transform = ANATOMY.fk()[p.channels[0].joint]
    for area in context.screen.areas if context.screen else ():
        if area.type=="VIEW_3D":
            view = area.spaces.active.region_3d
            view.view_location = rig().matrix_world @ Vector(transform.position_m)
            view.view_distance = .58 if p.region!="foot" else .50
            view.view_perspective = "ORTHO"
            view.view_rotation = Quaternion((0,0,1),radians(17)) @ Quaternion((1,0,0),radians(75))
            area.tag_redraw()


def apply():
    global REVISION
    LEGACY["apply_pose"]()
    REVISION = ENGINE.state.revision


def display_body(context,mode):
    for obj in context.scene.objects:
        if obj.name not in INVENTORY["meshes"]:
            continue
        if mode=="full":
            obj.hide_set(HIDDEN[obj.name],view_layer=context.view_layer)
        elif mode=="skin":
            obj.hide_set(obj.name!="body",view_layer=context.view_layer)
        else:
            obj.hide_set(obj.name not in ("cloth1","metal"),view_layer=context.view_layer)
    redraw()


def stop():
    global STATUS
    QUEUED.clear()
    STATUS = "Finishing the bounded segment" if ENGINE.active else "Stopped"


def command(request, constraints=()):
    global STATUS
    result = ENGINE.submit(OWNER,request.compile(ENGINE,PROFILES,constraints=constraints))
    STATUS = result.reason or result.status.title()
    return result


def tick():
    global PREV,STATUS
    if not ACTIVE or not session():
        return None
    now = monotonic()
    dt,PREV = min(.05,max(0.,now-PREV)),now
    try:
        if not ENGINE.active and QUEUED:
            command(QUEUED.pop(0))
        elif not ENGINE.active:
            return .2  # Idle UI and axes draw on interaction.
        if ENGINE.active:
            result = ENGINE.tick(dt)
            if REVISION!=ENGINE.state.revision:
                apply()
                if WITNESS:
                    WITNESS.update({"left_wrist":PROFILES["left_wrist"].decode(ENGINE.state)})
                    bpy.context.view_layer.update()
            STATUS = f"{result.status.title()} {result.progress:.0%}"
            if result.status=="failed":
                QUEUED.clear()
        redraw()
    except (ValueError,PermissionError) as error:
        QUEUED.clear()
        STATUS = str(error)
        redraw()
    return 1/30


def wake():
    global PREV
    PREV = monotonic()
    if not bpy.app.timers.is_registered(tick):
        bpy.app.timers.register(tick,first_interval=.01)


def reset():
    global STATUS
    if ENGINE.active:
        raise ValueError("Let the current segment finish before returning to bind")
    QUEUED.clear()
    ENGINE.reset(OWNER)
    if WITNESS:
        WITNESS.update({})
    apply()
    STATUS = "Bind pose"


def enter(context):
    global ACTIVE,ENGINE,OVERLAY,HIDDEN
    if ACTIVE:
        return
    if LEGACY["active"]():
        raise ValueError("Exit the active UES-1 preview first")
    LEGACY["enter"](context)
    if bpy.app.timers.is_registered(LEGACY["timer"]):
        bpy.app.timers.unregister(LEGACY["timer"])
    legacy_state=LEGACY["enter"].__globals__
    if legacy_state["DRAW_HANDLE"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(legacy_state["DRAW_HANDLE"],"WINDOW")
        legacy_state["DRAW_HANDLE"]=None
    ENGINE = legacy_state["ENGINE"]
    ACTIVE=True
    HIDDEN = {obj.name:obj.hide_get(view_layer=context.view_layer) for obj in context.scene.objects
              if obj.name in INVENTORY["meshes"]}
    OVERLAY=bpy.types.SpaceView3D.draw_handler_add(draw_axes,(),"WINDOW","POST_VIEW")
    select_profile(context.scene.ues20,context)
    position_profile(context,profile(context))
    wake()


def leave(context):
    global ACTIVE,WITNESS,OVERLAY,LAST_MEASURE
    if not ACTIVE:
        return
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    if OVERLAY is not None:
        bpy.types.SpaceView3D.draw_handler_remove(OVERLAY,"WINDOW")
        OVERLAY=None
    if WITNESS:
        WITNESS.close()
        WITNESS=None
    display_body(context,"full")
    QUEUED.clear()
    PATCHES.clear()
    LAST_MEASURE=None
    ACTIVE=False
    LEGACY["leave"](context)


def choose(context,key):
    p=PROFILES[key]
    state=context.scene.ues20
    state.region=p.region
    state.profile=key
    position_profile(context,p)
    return p


def measure(p, *, deep=False):
    if p.key not in PATCHES:
        raise ValueError("Capture the reference patch at bind first")
    return PATCHES[p.key].measure(deep=deep)


def bind_patch(p):
    if ENGINE.active or ENGINE.state.pose.transforms!=ANATOMY.fk():
        raise ValueError("Capture the reference patch at bind")
    obj=bpy.data.objects["body"]
    PATCHES[p.key]=Patch(obj,{ANATOMY.segments[k].bone for k in p.joints})


def witness(active):
    global WITNESS
    if active and WITNESS is None:
        values=PROFILES["left_wrist"].decode(ENGINE.state)
        WITNESS=Witness(bpy.data.objects["body"],ANATOMY.segments["joint.left_hand"].bone)
        WITNESS.update({"left_wrist":values})
        bpy.context.view_layer.update()
    elif not active and WITNESS:
        WITNESS.close()
        WITNESS=None
        bpy.context.view_layer.update()


def obstacle_request(p):
    values=dict(p.neutral)
    values["dorsiflexion"]=radians(3)
    probe=Probe(p.channels[0].joint,(0.,.08,0.))
    start = probe.position(ENGINE.state.pose.transforms)
    move=requested(p,values).compile(ENGINE,PROFILES)
    orientations={t.goal.joint:t.goal.orientation_xyzw for t in move.objectives}
    end=probe.position(ANATOMY.fk(orientations))
    delta=Vector(start)-Vector(end)
    normal=tuple(delta.normalized())
    limit=sum(n*(a+b)*.5 for n,a,b in zip(normal,start,end))
    return command(requested(p,values),constraints=(Plane(probe,normal,limit,"diagnostic obstacle"),))


def guided(context):
    state=context.scene.ues20
    reset()
    witness(state.test=="witness")
    selected={"wrist":"left_wrist","ankle":"left_ankle","cervical":"cervical",
              "combined":"left_wrist","constraint":"right_ankle","witness":"left_wrist"}[state.test]
    p=choose(context,selected)
    bind_patch(p)
    if state.test=="combined":
        targets = tuple((key,(("flexion",radians(3)),("deviation",radians(1))))
                        for key in ("left_wrist","right_wrist"))
        command(AnatomicalMove(uuid4().hex,targets))
    elif state.test=="constraint":
        obstacle_request(p)
    elif state.test=="witness":
        command(requested(p,{"flexion":radians(4),"deviation":0.}))
    else:
        axes=tuple(p.axes)[:2] if state.test=="wrist" else (p.channels[0].key,)
        QUEUED.extend(requested(p,values) for values in sweep(p,axes))
    wake()


def draw_axes():
    global DRAWS
    if not ACTIVE or not session() or not bpy.context.scene.ues20.axes:
        return
    p=PROFILES.get(bpy.context.scene.ues20.profile)
    if p is None:
        return
    state=ENGINE.state
    try:
        observed=p.decode(state)
    except ValueError:
        return
    shader=gpu.shader.from_builtin("UNIFORM_COLOR")
    depth=gpu.state.depth_test_get()
    try:
        gpu.state.depth_test_set("NONE")
        shader.bind()
        for i,ch in enumerate(p.channels):
            bone = rig().pose.bones[ANATOMY.segments[ch.joint].bone]
            matrix=rig().matrix_world@bone.matrix
            axis=Vector(ch.local_axis)
            lo,hi=p.remaining(ch.key,observed)
            perpendicular=axis.orthogonal().normalized()*.115
            arc=[matrix@(Quaternion(axis,lo+(hi-lo)*j/18)@perpendicular) for j in range(19)]
            points=[matrix.translation,matrix@(axis*.105)]
            points.extend(q for j in range(len(arc)-1) for q in arc[j:j+2])
            shader.uniform_float("color",(*((1.,.42,.36),(.35,1.,.56),(.35,.73,1.))[i],1.))
            batch_for_shader(shader,"LINES",{"pos":points}).draw(shader)
        DRAWS+=1
    finally:
        gpu.state.depth_test_set(depth)


class Command(bpy.types.Operator):
    bl_idname="ues20.lab"
    bl_label="UES-2.0 anatomical preview"
    action: StringProperty()

    @classmethod
    def poll(cls,context):
        return session()

    def execute(self,context):
        global STATUS,LAST_MEASURE
        try:
            if self.action=="enter":
                enter(context)
            elif not ACTIVE:
                return {"CANCELLED"}
            elif self.action=="leave":
                leave(context)
            elif self.action=="review":
                guided(context)
            elif self.action=="stop":
                stop()
            elif self.action=="reset":
                reset()
            elif self.action in ("skin","clothing","full"):
                display_body(context,self.action)
            elif self.action=="focus":
                position_profile(context,profile(context))
            elif self.action=="witness":
                witness(WITNESS is None)
            elif self.action=="measure":
                start=perf_counter()
                p=profile(context)
                if p.key not in PATCHES:
                    bind_patch(p)
                LAST_MEASURE={"profile":p.key,**measure(p,deep=True),"ms":(perf_counter()-start)*1000}
                STATUS="Measured evaluated mesh"
            elif self.action=="record":
                state=context.scene.ues20
                data=read(OUTPUT) if OUTPUT.is_file() else {"schema":"mk37.ues2.owner/1",
                         "publication_sha256":sha(PUBLISHED),"observations":[]}
                data["observations"].append({"test":state.test,"profile":state.profile,"status":state.verdict,
                    "note":state.note,"motor_feedback":ENGINE.feedback.to_wire(),"mesh":LAST_MEASURE})
                atomic_json(OUTPUT,data)
                state.note=""
                cases=[row[0] for row in REVIEW]
                i=cases.index(state.test)
                state.test=cases[min(i+1,len(cases)-1)]
                STATUS=f"Recorded {state.verdict}"
            else:
                p=profile(context)
                if self.action=="move":
                    values={a.key:radians(context.scene.ues20.channels[i]) for i,a in enumerate(p.channels)}
                    command(requested(p,values))
                elif self.action=="preferred":
                    command(requested(p,p.preferred))
                elif self.action=="sweep":
                    if ENGINE.active:
                        raise ValueError("Let the motion settle before starting a sweep")
                    QUEUED[:]=[requested(p,values) for values in sweep(p,tuple(p.axes))]
                elif self.action=="generate":
                    rng=Random(37020+ENGINE.state.revision)
                    values=next(sweep(p,tuple(p.axes)))
                    command(requested(p,{k:v*rng.uniform(-1.,1.) for k,v in values.items()}))
                else:
                    return {"CANCELLED"}
                wake()
        except (ValueError,PermissionError,KeyError) as error:
            STATUS=str(error)
            self.report({"WARNING"},STATUS)
            redraw()
            return {"CANCELLED"}
        redraw()
        return {"FINISHED"}


def button(layout,title,action):
    layout.operator(Command.bl_idname,text=title).action=action


class Panel(bpy.types.Panel):
    bl_idname="UES20_PT_anatomy"
    bl_label="UES-2.0 Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"

    @classmethod
    def poll(cls,context):
        return session()

    def draw(self,context):
        layout=self.layout
        if not ACTIVE:
            button(layout,"Enable Experimental Anatomy","enter")
            return
        state=context.scene.ues20
        layout.label(text="Experimental · anatomy unqualified")
        button(layout,"Exit to existing Lab","leave")
        guide=layout.box()
        guide.prop(state,"test",text="")
        button(guide,"Run Review Case","review")
        guide.prop(state,"verdict",text="")
        guide.prop(state,"note")
        button(guide,"Save Verdict / Next","record")
        layout.label(text=STATUS)
        features=layout.column()
        features.enabled=not ENGINE.active
        features.prop(state,"region")
        features.prop(state,"profile")
        row=features.row(align=True)
        for text,key in (("Full","full"),("Skin","skin"),("Clothing","clothing")):
            button(row,text,key)
        p=PROFILES.get(state.profile)
        if p is None:
            line=INVENTORY["regions"][state.region]
            features.label(text=f"{line['mapped']} mapped · no experimental profile")
            return
        features.prop(state,"axes")
        button(features,"Joint Close-up","focus")
        try:
            state_feedback=feedback(p,ENGINE.state)
        except ValueError:
            state_feedback=None
        for i,ch in enumerate(p.channels):
            features.label(text=ch.name)
            features.prop(state,"channels",index=i,text="Target °")
            if state_feedback:
                lo,hi=state_feedback["remaining"][ch.key]
                features.label(text=f"{degrees(state_feedback['angles'][ch.key]):.1f}° · {degrees(lo):.1f}–{degrees(hi):.1f}°")
        row=features.row(align=True)
        for label,kind in (("Move","move"),("Sweep","sweep"),("Generate","generate")):
            button(row,label,kind)
        row=features.row(align=True)
        button(row,"Preferred","preferred")
        button(row,"Reset","reset")
        button(layout,"Stop After Segment","stop")
        button(features,"Measure Skin Patch","measure")
        button(features,"Remove Witness" if WITNESS else "Show Witness","witness")
        if LAST_MEASURE:
            layout.label(text=f"Patch displacement {1000*LAST_MEASURE['max_displacement_m']:.2f} mm")


def main():
    def guard(original):
        def poll(cls,context):
            return not ACTIVE and original(context)
        return classmethod(poll)

    for key in ("LabCommand","MotionPanel","TargetGizmos"):
        cls=LEGACY[key]
        cls.poll=guard(cls.poll)
    LEGACY["main"]()
    for cls in (UiState,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues20=PointerProperty(type=UiState)
    sys.modules["ues20_live_lab"]=SimpleNamespace(
        engine=lambda:ENGINE,active=lambda:ACTIVE,rig=rig,measure=measure,bind_patch=bind_patch,
        profiles=PROFILES,owner=OWNER,session_file=LEGACY["BASE"]["SESSION_FILE"],report=OUTPUT,
        anatomy=ANATOMY,witness=lambda:WITNESS,draws=lambda:DRAWS,queued=lambda:len(QUEUED),
        status=lambda:STATUS,
    )


if __name__=="__main__":
    main()
