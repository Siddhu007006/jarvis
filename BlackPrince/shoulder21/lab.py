"""UES-2.1 inspection in the existing hash-pinned disposable Movement Lab."""
import os
from pathlib import Path
from random import Random
import runpy
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"movement_lab")]
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, read, sha
from BlackPrince.shoulder21.profile import BIND, FIELDS, LIMITS, SIDES, ShoulderGoal, ShoulderMove, engine, key
from BlackPrince.shoulder21.publication import PUBLISHED
from BlackPrince.shoulder21.surface import RimCorrective, mirror

EARLIER = runpy.run_path(str(ROOT/"ues2/lab.py"),run_name="ues21_previous")
LEGACY = EARLIER["LEGACY"]
MODEL = load_anatomy()
OWNER = "ues21-lab"
REPORT = Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues21-{uuid4().hex}.json"
TESTS = (
    ("left","Left shoulder","Forward elevation and descent while right stays at bind"),
    ("right","Right shoulder","Lateral elevation and descent while left stays at bind"),
    ("girdle","Both shoulder girdles","Elevation, depression, protraction, retraction and roll"),
    ("rotation","Axial rotation with elevation","Opposing humeral rotations in different planes"),
    ("high","High elevation","150–160° diagnostic range. Inspect skin and garment separately"),
    ("generated","Asymmetric combined targets","Seeded multi-axis requests generated at runtime"),
)
LABELS = ("Arm elevation","Plane · forward to lateral","Humeral external rotation",
          "Girdle elevation","Girdle protraction","Girdle roll")
VIEWS = {"front":(0.,-1.,.07),"side":(1.,0.,.06),"rear":(0.,1.,.07),"three_quarter":(.68,-1.,.22)}
ACTIVE = False
MOTOR = None
CORRECTIVE = None
DRAW = None
DRAWS = 0
HIDDEN = {}
QUEUE = []
GUIDE = None
COMPLETED = None
TRACE = []
STATUS = "Ready"
LAST = 0.
REVISION = -1
VIEW = "three_quarter"


class Settings(bpy.types.PropertyGroup):
    side: EnumProperty(name="Actuate",items=[(s,s.title(),"") for s in (*SIDES,"both")],default="both")
    speed: FloatProperty(name="Movement speed",min=.15,max=.32,default=.26,precision=2)
    axes: BoolProperty(name="Axes and limit arcs",default=True)
    case: EnumProperty(name="Review case",items=TESTS)
    verdict: EnumProperty(name="Owner verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])
    note: StringProperty(name="Observation",maxlen=512)


for side in SIDES:
    for field,label,(low,high),default in zip(FIELDS,LABELS,LIMITS,BIND):
        Settings.__annotations__[f"{side}_{field}"] = FloatProperty(
            name=label,description="Degrees in the experimental Black Prince shoulder chart",
            min=low,max=high,default=default,precision=1)


def rig():
    return EARLIER["rig"]()


def context_settings(context):
    return context.scene.ues21


def redraw():
    EARLIER["redraw"]()


def mirror_visible(context):
    global REVISION
    mirror(rig(),MOTOR)
    if CORRECTIVE.shape.mute:
        context.view_layer.update()
    else:
        CORRECTIVE.update(context,neutral=MOTOR.state.pose.transforms==MOTOR.kinematics.anatomy.bind)
    REVISION=MOTOR.state.revision


def focus(context,name):
    global VIEW
    VIEW=name
    s=context_settings(context).side
    center=(0.,-.004,1.40) if s=="both" else MODEL.fk()[key(s,"upper_arm")].position_m
    direction=Vector(VIEWS[name])
    if name=="side" and s=="right":
        direction.x=-1
    for area in context.screen.areas:
        if area.type=="VIEW_3D":
            view=area.spaces.active.region_3d
            view.view_location=rig().matrix_world@Vector(center)
            view.view_rotation=direction.to_track_quat("Z","Y")
            view.view_distance=.85 if s=="both" else .59
            view.view_perspective="ORTHO"


def display(context,skin_only):
    for name,was_hidden in HIDDEN.items():
        obj=bpy.data.objects[name]
        obj.hide_set(name!="body" if skin_only else was_hidden,view_layer=context.view_layer)


def submit(request):
    result=MOTOR.submit(OWNER,request.compile(MOTOR))
    if result.status!="accepted":
        raise ValueError(result.reason or result.status)
    return result.command_id


def schedule():
    global LAST
    LAST=monotonic()
    if not bpy.app.timers.is_registered(tick):
        bpy.app.timers.register(tick,first_interval=.015)


def tick():
    global LAST, STATUS, GUIDE, COMPLETED
    if not ACTIVE:
        return None
    context=bpy.context
    now=monotonic()
    dt,LAST=min(.05,max(0.,now-LAST)),now
    try:
        if not MOTOR.active and QUEUE:
            if GUIDE:
                TRACE.append({"command_id":submit(QUEUE.pop(0))})
            else:
                submit(QUEUE.pop(0))
        if MOTOR.active:
            result=MOTOR.tick(dt)
            if REVISION!=MOTOR.state.revision:
                mirror_visible(context)
            if GUIDE and result.status in ("reached","failed","cancelled"):
                TRACE[-1].update(result.to_wire())
                TRACE[-1]["anatomy"]=MOTOR.kinematics.anatomy.feedback(MOTOR.state)
            if result.status in ("failed","cancelled"):
                QUEUE.clear()
                GUIDE=None
            STATUS=f"{result.status.title()} {result.progress:.0%}"
            redraw()
            return 1/30
        if GUIDE:
            case,GUIDE=GUIDE,None
            if TRACE and all(r.get("status")=="reached" for r in TRACE):
                COMPLETED={"case":case,"segments":list(TRACE),"speed":context_settings(context).speed}
                STATUS="Review complete · inspect and save your verdict"
    except (ValueError,PermissionError,RuntimeError) as error:
        QUEUE.clear()
        GUIDE=None
        STATUS=str(error)
    redraw()
    return None


def guides(case,speed):
    bind=ShoulderGoal()
    if case=="left":
        pairs=[(ShoulderGoal(e,8.,10.),bind) for e in (42.,92.,137.,64.)]
    elif case=="right":
        pairs=[(bind,ShoulderGoal(e,85.,12.)) for e in (40.,95.,143.,62.)]
    elif case=="girdle":
        pairs=[(ShoulderGoal(90.,90.,0.,lift,slide,roll),
                ShoulderGoal(90.,90.,0.,-lift,-slide,-roll)) for lift,slide,roll in
               ((6.,7.,5.),(0.,-7.,0.),(-6.,6.,-5.))]
    elif case=="rotation":
        pairs=[(ShoulderGoal(e,35.,x),ShoulderGoal(e,82.,-x))
               for e,x in ((75.,24.),(113.,-20.),(145.,17.))]
    elif case=="high":
        pairs=[(ShoulderGoal(e,45.,10.),ShoulderGoal(e,83.,-5.)) for e in (120.,150.,160.)]
    else:
        rng=Random(372101)
        pairs=[tuple(ShoulderGoal(rng.uniform(65.,145.),rng.uniform(10.,88.),rng.uniform(-16.,16.),
                rng.uniform(-4.,4.),rng.uniform(-5.,5.),rng.uniform(-4.,4.)) for _ in SIDES) for i in range(4)]
    return [ShoulderMove(a,b,speed) for a,b in pairs]


def enter(context):
    global ACTIVE,MOTOR,CORRECTIVE,DRAW,HIDDEN,STATUS,COMPLETED
    if EARLIER["enter"].__globals__["ACTIVE"] or LEGACY["active"]():
        raise ValueError("Exit the current anatomical preview first")
    LEGACY["enter"](context)
    try:
        if bpy.app.timers.is_registered(LEGACY["timer"]):
            bpy.app.timers.unregister(LEGACY["timer"])
        state=LEGACY["enter"].__globals__
        if state["DRAW_HANDLE"] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(state["DRAW_HANDLE"],"WINDOW")
            state["DRAW_HANDLE"]=None
        MOTOR=engine(MODEL)
        CORRECTIVE=RimCorrective(bpy.data.objects["body"],bpy.data.objects["cloth1"],rig())
        HIDDEN={obj.name:obj.hide_get(view_layer=context.view_layer) for obj in context.scene.objects if obj.type=="MESH"}
        ACTIVE=True
        COMPLETED=None
        mirror_visible(context)
        DRAW=bpy.types.SpaceView3D.draw_handler_add(draw_axes,(),"WINDOW","POST_VIEW")
        focus(context,"three_quarter")
        STATUS="Bind pose · choose a review case or set targets"
    except Exception:
        leave(context)
        raise


def leave(context):
    global ACTIVE,DRAW,CORRECTIVE,GUIDE,COMPLETED
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    if DRAW is not None:
        bpy.types.SpaceView3D.draw_handler_remove(DRAW,"WINDOW")
        DRAW=None
    if CORRECTIVE is not None:
        CORRECTIVE.close()
        CORRECTIVE=None
    if HIDDEN:
        display(context,False)
    QUEUE.clear()
    GUIDE=COMPLETED=None
    ACTIVE=False
    LEGACY["leave"](context)


def draw_axes():
    global DRAWS
    if not ACTIVE or not context_settings(bpy.context).axes:
        return
    shader=gpu.shader.from_builtin("UNIFORM_COLOR")
    depth=gpu.state.depth_test_get()
    try:
        gpu.state.depth_test_set("NONE")
        shader.bind()
        side=context_settings(bpy.context).side
        for s in SIDES if side=="both" else (side,):
            k=key(s,"upper_arm")
            origin=Vector(MOTOR.state.pose.transforms[k].position_m)
            current=MOTOR.kinematics.anatomy.decode(s,MOTOR.state)
            max_e=160.-2.1*max(0.,current.plane_deg-90.)
            points=[]
            for i in range(21):
                e=25.+(max_e-25.)*i/20
                goal=ShoulderGoal(e,current.plane_deg)
                _,_,orientation,_=MOTOR.kinematics.anatomy.build_shoulder(s,goal)
                from BlackPrince.ues.anatomy import rotate
                points.append(rig().matrix_world@(origin+.12*Vector(rotate(orientation,(0.,1.,0.)))))
            shader.uniform_float("color",(.24,.82,1.,.85) if s=="left" else (1.,.54,.32,.85))
            batch_for_shader(shader,"LINE_STRIP",{"pos":points}).draw(shader)
            bone=rig().pose.bones[MODEL.segments[k].bone]
            batch_for_shader(shader,"LINES",{"pos":[rig().matrix_world@bone.head,
                                                  rig().matrix_world@bone.tail]}).draw(shader)
            p=rig().matrix_world@origin
            for axis,color in zip(((.045,0,0),(0,.045,0),(0,0,.045)),
                                  ((1.,.3,.3,1.),(.3,1.,.4,1.),(.36,.55,1.,1.))):
                shader.uniform_float("color",color)
                batch_for_shader(shader,"LINES",{"pos":[p,p+Vector(axis)]}).draw(shader)
        DRAWS+=1
    finally:
        gpu.state.depth_test_set(depth)


def record(settings):
    proof=COMPLETED if COMPLETED and COMPLETED["case"]==settings.case else None
    if proof and proof["segments"][-1]["pose_revision"]!=MOTOR.state.revision:
        proof=None
    if settings.verdict!="NOT TESTED" and not proof:
        raise ValueError("Complete the selected guided case before recording a verdict")
    report=read(REPORT) if REPORT.is_file() else {
        "schema":"mk37.ues2.shoulder_owner/1","publication_sha256":sha(PUBLISHED),"observations":[]}
    report["observations"].append({"case":settings.case,"owner_verdict":settings.verdict,"note":settings.note,
         "completed_trace":proof,"view":VIEW,"skin_only":bpy.data.objects["cloth1"].hide_get(),
         "rim_corrective_enabled":not CORRECTIVE.shape.mute})
    atomic_json(REPORT,report)


class Command(bpy.types.Operator):
    bl_idname="ues21.lab"
    bl_label="UES-2.1 shoulder review"
    action: StringProperty()

    @classmethod
    def poll(cls,context):
        return EARLIER["session"]()

    def execute(self,context):
        global GUIDE, COMPLETED, STATUS
        settings=context_settings(context)
        try:
            if self.action=="enter":
                enter(context)
            elif not ACTIVE:
                return {"CANCELLED"}
            elif self.action=="leave":
                leave(context)
            elif self.action in VIEWS:
                focus(context,self.action)
            elif self.action in ("skin","dressed"):
                display(context,self.action=="skin")
            elif self.action=="compare":
                CORRECTIVE.shape.mute=not CORRECTIVE.shape.mute
                mirror_visible(context)
            elif self.action=="stop":
                # The nonlinear chart is certified for rest-to-rest segments.
                # The existing segment finishes before admitting any new request.
                QUEUE.clear()
                GUIDE=None
                STATUS="Stopping after the current bounded segment"
            elif self.action=="record":
                record(settings)
                STATUS=f"Saved {settings.verdict}"
            elif MOTOR.active or QUEUE:
                raise ValueError("Let the current movement finish")
            elif self.action=="reset":
                MOTOR.reset(OWNER)
                COMPLETED=None
                mirror_visible(context)
                for s in SIDES:
                    for field,value in zip(FIELDS,BIND):
                        setattr(settings,f"{s}_{field}",value)
                STATUS="Bind pose"
            elif self.action=="review":
                COMPLETED=None
                TRACE.clear()
                QUEUE[:]=guides(settings.case,settings.speed)
                if MOTOR.state.pose.transforms!=MOTOR.kinematics.anatomy.bind:
                    bind=ShoulderGoal()
                    QUEUE.insert(0,ShoulderMove(bind,bind,settings.speed))
                GUIDE=settings.case
                schedule()
            elif self.action=="move":
                def goal(s):
                    return ShoulderGoal(*(getattr(settings,f"{s}_{field}") for field in FIELDS))
                selected=[goal(s) if settings.side in (s,"both") else None for s in SIDES]
                submit(ShoulderMove(*selected,settings.speed))
                COMPLETED=None
                schedule()
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError) as exc:
            STATUS=str(exc)
            self.report({"WARNING"},STATUS)
            redraw()
            return {"CANCELLED"}
        redraw()
        return {"FINISHED"}


def button(layout,label,action):
    layout.operator(Command.bl_idname,text=label).action=action


class Panel(bpy.types.Panel):
    bl_idname="UES21_PT_shoulder"
    bl_label="UES-2.1 Shoulder Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"

    @classmethod
    def poll(cls,context):
        return EARLIER["session"]()

    def draw(self,context):
        layout=self.layout
        if not ACTIVE:
            button(layout,"Open Shoulder Review","enter")
            return
        s=context_settings(context)
        layout.label(text="Staged · anatomical qualification pending")
        button(layout,"Exit to existing Movement Lab","leave")
        layout.label(text=STATUS)
        review=layout.box()
        review.prop(s,"case",text="")
        button(review,"Run Selected Review","review")
        review.prop(s,"verdict",text="")
        review.prop(s,"note")
        button(review,"Save Owner Verdict","record")
        layout.prop(s,"side")
        layout.prop(s,"speed",slider=True)
        layout.prop(s,"axes")
        r=layout.row(align=True)
        for name,action in (("Front","front"),("Side","side"),("Rear","rear"),("¾","three_quarter")):
            button(r,name,action)
        r=layout.row(align=True)
        button(r,"Skin","skin")
        button(r,"Dressed","dressed")
        button(layout,"Rim off · enable" if CORRECTIVE.shape.mute else "Rim on · compare off","compare")
        for side in SIDES if s.side=="both" else (s.side,):
            b=layout.box()
            b.label(text=side.title())
            q=MOTOR.kinematics.anatomy.decode(side,MOTOR.state)
            b.label(text=f"Elevation {q.elevation_deg:.1f}° · plane {q.plane_deg:.1f}°")
            b.label(text="Max 160°; posterior and axial reach taper")
            for field in FIELDS:
                b.prop(s,f"{side}_{field}",slider=True)
        r=layout.row(align=True)
        button(r,"Apply Targets","move")
        button(r,"Reset","reset")
        button(layout,"Stop Sweep After Segment","stop")


def main():
    def guard(original):
        def poll(cls,context):
            return not ACTIVE and original(context)
        return classmethod(poll)

    for module,names in ((EARLIER,("Command","Panel")),(LEGACY,("LabCommand","MotionPanel","TargetGizmos"))):
        for name in names:
            cls=module[name]
            cls.poll=guard(cls.poll)
    EARLIER["main"]()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues21=PointerProperty(type=Settings)
    sys.modules["ues21_live_lab"]=SimpleNamespace(motor=lambda:MOTOR,active=lambda:ACTIVE,rig=rig,
        queue=lambda:len(QUEUE),status=lambda:STATUS,completed=lambda:COMPLETED,report=REPORT,
        draws=lambda:DRAWS,session_file=LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
