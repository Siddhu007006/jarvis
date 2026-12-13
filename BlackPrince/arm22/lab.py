"""Extend the existing Anatomy Lab with an owner review of the shared arm motor."""
import os
from pathlib import Path
from random import Random
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
from mathutils import Vector
from numpy.linalg import LinAlgError

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.arm22.profile import ArmMove, ElbowGoal, MAX_FLEX, engine
from BlackPrince.arm22.publication import PUBLISHED
from BlackPrince.arm22.surface import ArmCorrective, mirror
from BlackPrince.shoulder21 import lab as previous
from BlackPrince.shoulder21.profile import ShoulderGoal, SIDES
from BlackPrince.ues.publication import atomic_json, read, sha

OWNER = "ues22-lab"
REPORT = Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues22-{uuid4().hex}.json"
CASES = (
    ("left","Left elbow range","Hinge motion while the right arm stays at bind"),
    ("right","Right elbow range","Hinge motion while the left arm stays at bind"),
    ("roll","Pronation and supination","Check hand and distributed shaft rotation at two flexion angles"),
    ("depth","Repeated deep flexion","Compare inner crease and outer silhouette at 130° and 138°"),
    ("shoulder","Shoulder and elbow together","Run both ends of each arm through the same motor"),
    ("asymmetric","Asymmetric combined targets","Repeatable, generated bilateral targets"),
)
VIEWS = previous.VIEWS
SESSION = None


class Settings(bpy.types.PropertyGroup):
    side: EnumProperty(name="Actuate",items=[(s,s.title(),"") for s in (*SIDES,"both")],default="both")
    focus: EnumProperty(name="Close-up",items=[("elbow","Elbow",""),("shaft","Forearm","")])
    speed: FloatProperty(name="Movement speed",min=.15,max=.40,default=.32,precision=2)
    shoulder: BoolProperty(name="Include shoulder targets")
    loop: BoolProperty(name="Loop guided case",default=False)
    case: EnumProperty(name="Review case",items=CASES)
    verdict: EnumProperty(name="Verdict",items=[(s,s.title(),"") for s in ("NOT TESTED","PASS","FAIL")])
    note: StringProperty(name="Observation",maxlen=512)


for side in SIDES:
    for field,label,low,high,default in (
        ("flexion","Elbow flexion",0.,MAX_FLEX,80.),("pronation","Pronation / supination",-70.,89.,0.),
        ("elevation","Shoulder elevation",25.,160.,90.),("plane","Shoulder plane",-12.,120.,90.),
        ("rotation","Humeral external rotation",-30.,30.,0.),
    ):
        Settings.__annotations__[f"{side}_{field}"] = FloatProperty(
            name=label,min=low,max=high,default=default,precision=1)


def guide(case, model, speed):
    left, right = (model.arms[s].bind_goal for s in SIDES)
    def goal(f, p=20.):
        return ElbowGoal(f,p)
    if case=="left":
        return [ArmMove(goal(f),right,speed=speed) for f in (30.,75.,118.,138.,55.,0.)]
    if case=="right":
        return [ArmMove(left,goal(f),speed=speed) for f in (30.,75.,118.,138.,55.,0.)]
    if case=="roll":
        return [ArmMove(goal(f,p),goal(f,-p),speed=speed)
                for f,p in ((42.,62.),(42.,-65.),(94.,63.),(94.,-67.))]
    if case=="depth":
        return [ArmMove(goal(f,45.),goal(f,45.),speed=speed) for f in (38.,130.,58.,138.,48.,138.)]
    if case=="shoulder":
        return [ArmMove(goal(f,25.),goal(f,-35.),ShoulderGoal(e,43.,9.),
                        ShoulderGoal(e-8.,73.,-12.),speed)
                for f,e in ((62.,57.),(103.,103.),(128.,128.),(72.,76.))]
    rng = Random(372202)
    return [ArmMove(*(goal(rng.uniform(22.,130.),rng.uniform(-53.,64.)) for s in SIDES),
                    *(ShoulderGoal(rng.uniform(55.,113.),rng.uniform(14.,85.),rng.uniform(-15.,15.))
                      for s in SIDES),speed) for _ in range(5)]


class Review:
    def __init__(self, context):
        self.motor = engine(previous.MODEL)
        self.model = self.motor.kinematics.anatomy
        self.shape = ArmCorrective(bpy.data.objects["body"],previous.rig(),self.model)
        self.upstream = None
        self.queued = []
        self.trace = []
        self.case = None
        self.completed = None
        self.clock = monotonic()
        self.revision = -1
        self.status = "Bind pose"
        self.paused = False
        self.view = "three_quarter"
        try:
            self.update(context)
            self.focus(context,self.view)
        except Exception:
            self.shape.close()
            raise

    def update(self, context):
        pose = self.motor.state.pose.transforms
        shoulder = tuple(pose[k] for k in sorted(self.model.shoulders.preview))
        mirror(previous.rig(),self.motor)
        if shoulder!=self.upstream:
            previous.CORRECTIVE.update(context,neutral=shoulder==tuple(
                self.model.bind[k] for k in sorted(self.model.shoulders.preview)))
            self.upstream = shoulder
        self.shape.update(context,self.model.goals(self.motor.state))
        self.revision = self.motor.state.revision

    def focus(self, context, view):
        settings = context.scene.ues22
        self.view = view
        side = settings.side if settings.side in SIDES else ("right" if settings.case=="right" else "left")
        sides = (side,) if settings.side in SIDES or settings.case in ("left","right") else SIDES
        rig = previous.rig()
        target = Vector()
        for s in sides:
            arm = self.model.arms[s]
            elbow = rig.pose.bones[self.model.segments[arm.lower].bone].head
            hand = rig.pose.bones[self.model.segments[arm.hand].bone].head
            target += elbow if settings.focus=="elbow" else elbow.lerp(hand,.55)
        target /= len(sides)
        direction = Vector(VIEWS[view])
        if view=="side" and side=="right":
            direction.x = -1.
        for area in context.screen.areas if context.screen else ():
            if area.type=="VIEW_3D":
                camera = area.spaces.active.region_3d
                camera.view_location = rig.matrix_world @ target
                camera.view_rotation = direction.to_track_quat("Z","Y")
                camera.view_distance = .62 if len(sides)==1 else 1.22
                camera.view_perspective = "ORTHO"

    def wake(self):
        self.clock = monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.012)

    def submit(self, motion):
        result = self.motor.submit(OWNER,motion.compile(self.motor))
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)
        self.status = "Moving"
        return result

    def start_guide(self, settings):
        self.case = settings.case
        self.trace.clear()
        self.completed = None
        self.paused = False
        speed = round(settings.speed,2)
        self.queued = guide(self.case,self.model,speed)
        at_bind = self.motor.state.pose.transforms == self.model.bind
        if not at_bind:
            rest = tuple(f.bind_goal for f in self.model.arms.values())
            self.queued.insert(0,ArmMove(*rest,ShoulderGoal(),ShoulderGoal(),speed))
        self.wake()

    def advance(self, context):
        now = monotonic()
        elapsed, self.clock = min(.05,max(0.,now-self.clock)),now
        if self.paused:
            return .1
        if not self.motor.active and self.queued:
            move = self.queued.pop(0)
            self.submit(move)
            if self.case:
                self.trace.append({"request":move.to_wire()})
        if self.motor.active:
            result = self.motor.tick(elapsed)
            if self.revision!=self.motor.state.revision:
                self.update(context)
            self.status = f"{result.status.title()} {result.progress:.0%}"
            if result.status in ("failed","cancelled"):
                self.case = None
                self.queued.clear()
            elif result.status=="reached" and self.case:
                self.trace[-1].update(result.to_wire())
                self.trace[-1]["anatomy"] = self.model.feedback(self.motor.state)
            return 1/30
        if self.case:
            self.completed = {"case":self.case,"segments":list(self.trace),"revision":self.motor.state.revision}
            self.case = None
            self.status = "Guide complete · inspect pose and save verdict"
            s = context.scene.ues22
            if s.loop and s.case==self.completed["case"]:
                self.start_guide(s)
                return .2
        return None

    def save(self, settings):
        proof = self.completed
        if (proof is None or proof["case"]!=settings.case or
                proof["revision"]!=self.motor.state.revision):
            proof = None
        if settings.verdict!="NOT TESTED" and proof is None:
            raise ValueError("Complete the selected guide and save before changing pose")
        report = read(REPORT) if REPORT.is_file() else {
            "schema":"mk37.ues2.arm_owner/1","publication_sha256":sha(PUBLISHED),"observations":[]}
        report["observations"].append({"case":settings.case,"owner_verdict":settings.verdict,
            "view":self.view,"close_up":settings.focus,"skin_only":bpy.data.objects["cloth1"].hide_get(),
            "arm_corrective_enabled":not self.shape.shape.mute,"note":settings.note,"completed_trace":proof})
        atomic_json(REPORT,report)
        self.status = f"Saved {settings.verdict}"


def tick():
    if SESSION is None:
        return None
    try:
        interval = SESSION.advance(bpy.context)
    except (ValueError,PermissionError,RuntimeError,LinAlgError) as error:
        SESSION.status = str(error)
        SESSION.queued.clear()
        SESSION.case = None
        interval = None
    previous.redraw()
    return interval


def enter(context):
    global SESSION
    if previous.ACTIVE:
        raise ValueError("Exit the current shoulder review first")
    previous.enter(context)
    try:
        if previous.DRAW is not None:
            bpy.types.SpaceView3D.draw_handler_remove(previous.DRAW,"WINDOW")
            previous.DRAW=None
        SESSION = Review(context)
    except Exception:
        previous.leave(context)
        raise


def leave(context):
    global SESSION
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    SESSION.shape.close()
    SESSION = None
    previous.leave(context)


class Command(bpy.types.Operator):
    bl_idname = "ues22.lab"
    bl_label = "UES-2.2 upper-arm and forearm review"
    action: StringProperty()

    @classmethod
    def poll(cls, context):
        return previous.EARLIER["session"]()

    def execute(self, context):
        action, args = self.action, context.scene.ues22
        try:
            if action=="enter":
                if SESSION is not None:
                    raise ValueError("Arm review is already open")
                enter(context)
            elif SESSION is None:
                return {"CANCELLED"}
            elif action=="leave":
                leave(context)
            elif action in VIEWS:
                SESSION.focus(context,action)
            elif action in ("skin","dressed"):
                previous.display(context,action=="skin")
            elif action=="compare":
                SESSION.shape.shape.mute = not SESSION.shape.shape.mute
                SESSION.update(context)
            elif action=="record":
                SESSION.save(args)
            elif action=="pause":
                if SESSION.motor.active or SESSION.queued:
                    SESSION.paused = not SESSION.paused
                    SESSION.status = "Paused" if SESSION.paused else "Resuming"
                    SESSION.wake()
            elif action=="stop":
                SESSION.queued.clear()
                SESSION.case = None
                SESSION.paused = False
                SESSION.status = "Stopping after the current segment"
                SESSION.wake()
            elif SESSION.motor.active or SESSION.queued:
                raise ValueError("Wait for the current movement or stop the sweep")
            elif action=="reset":
                SESSION.motor.reset(OWNER)
                SESSION.completed = None
                SESSION.update(context)
                SESSION.status = "Bind pose"
            elif action=="review":
                SESSION.start_guide(args)
                SESSION.focus(context,SESSION.view)
            elif action=="move":
                arms, shoulders = [],[]
                for side in SIDES:
                    selected = args.side in (side,"both")
                    value = lambda name:getattr(args,f"{side}_{name}")
                    arms.append(ElbowGoal(value("flexion"),value("pronation")) if selected else None)
                    shoulders.append(ShoulderGoal(value("elevation"),value("plane"),value("rotation"))
                                     if selected and args.shoulder else None)
                SESSION.submit(ArmMove(*arms,*shoulders,round(args.speed,2)))
                SESSION.completed = None
                SESSION.wake()
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError) as error:
            if SESSION:
                SESSION.status = str(error)
            self.report({"WARNING"},str(error))
            previous.redraw()
            return {"CANCELLED"}
        previous.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname = "UES22_PT_arm"
    bl_label = "UES-2.2 Arm Anatomy Lab"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Black Prince"

    @classmethod
    def poll(cls,context):
        return previous.EARLIER["session"]()

    def draw(self, context):
        layout = self.layout
        def act(area,label,key):
            area.operator(Command.bl_idname,text=label).action=key
        if SESSION is None:
            act(layout,"Open Arm Review","enter")
            return
        s = context.scene.ues22
        act(layout,"Exit to existing Movement Lab","leave")
        layout.label(text=SESSION.status)
        review = layout.box()
        review.prop(s,"case",text="")
        act(review,"Run Selected Review","review")
        row = review.row(align=True)
        act(row,"Resume" if SESSION.paused else "Pause","pause")
        act(row,"Stop After Segment","stop")
        review.prop(s,"loop")
        review.prop(s,"verdict",text="")
        review.prop(s,"note")
        act(review,"Save Owner Verdict","record")
        layout.prop(s,"side")
        layout.prop(s,"focus")
        layout.prop(s,"speed",slider=True)
        row = layout.row(align=True)
        for name,key in (("Front","front"),("Side","side"),("Rear","rear"),("¾","three_quarter")):
            act(row,name,key)
        row=layout.row(align=True)
        act(row,"Skin","skin")
        act(row,"Dressed","dressed")
        act(layout,"Correction off · enable" if SESSION.shape.shape.mute else "Correction on · compare off","compare")
        layout.prop(s,"shoulder")
        feedback = SESSION.model.feedback(SESSION.motor.state)["sides"]
        for side in SIDES if s.side=="both" else (s.side,):
            p = feedback[side]
            group=layout.box()
            group.label(text=f"{side.title()} · flex {p['measured_flexion_deg']:.1f}° · roll {p['measured_pronation_deg']:.1f}°")
            lo,hi=SESSION.model.arms[side].limits(getattr(s,f"{side}_flexion"))
            group.label(text=f"Roll target bounds {lo:.1f}° to {hi:.1f}°")
            for name in ("flexion","pronation",*(("elevation","plane","rotation") if s.shoulder else ())):
                group.prop(s,f"{side}_{name}",slider=True)
        row=layout.row(align=True)
        act(row,"Apply Targets","move")
        act(row,"Reset","reset")


def main():
    def guard(original):
        def poll(cls,context):
            return SESSION is None and original(context)
        return classmethod(poll)

    for cls in (previous.Command,previous.Panel):
        cls.poll=guard(cls.poll)
    previous.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues22 = PointerProperty(type=Settings)
    sys.modules["ues22_live_lab"] = SimpleNamespace(
        current=lambda:SESSION, rig=previous.rig, report=REPORT,
        session_file=previous.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
