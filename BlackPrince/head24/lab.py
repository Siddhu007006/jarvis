"""Cervical controls in the existing disposable Black Prince Movement Lab."""
from datetime import datetime, timezone
import os
from pathlib import Path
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
from BlackPrince.arm22.profile import ArmMove, ElbowGoal, ShoulderGoal
from BlackPrince.hand23.surface import mirror
from BlackPrince.hand23r1 import lab as prior
from BlackPrince.head24.profile import CHEST, HEAD, LIMITS, NECK, CervicalMove, decode, engine
from BlackPrince.head24.publication import PUBLISHED
from BlackPrince.head24.surface import CervicalSurface
from BlackPrince.ues.publication import atomic_json, read, sha

ARM = prior.earlier.earlier
SHOULDER = ARM.previous
OWNER = "ues24"
REPORT = Path(os.environ["BLACKPRINCE_UES24_OWNER"])/f"ues24-{uuid4().hex}.json"
VIEWS = {"front":(0.,-1.,.06),"side":(1.,0.,.06),"rear":(0.,1.,.06),"quarter":(.67,-1.,.09)}
AXES = ("Look up / down","Turn left / right","Tilt left / right")
CASES = (
    ("pitch","Look up and down","Independent skull pitch in both directions"),
    ("turn","Turn left and right","Independent skull axial rotation"),
    ("tilt","Tilt left and right","Independent skull lateral flexion"),
    ("neck","Neck independent","Lower-cervical motion with skull control neutral"),
    ("combined","Combined cervical motion","Different lower-neck and skull axes"),
    ("aim","Change spatial target","Two generated rig-space targets"),
    ("thorax","Thorax and both arms","Head, neck, thorax and arm system share one snapshot"),
)
ZERO = (0.,0.,0.)
CURRENT = None


class Settings(bpy.types.PropertyGroup):
    def angles(label, limit):
        return FloatProperty(name=label,min=-limit,max=limit,precision=1)

    neck_pitch:angles(AXES[0],LIMITS[NECK][0])
    neck_turn:angles(AXES[1],LIMITS[NECK][1])
    neck_tilt:angles(AXES[2],LIMITS[NECK][2])
    head_pitch:angles(AXES[0],LIMITS[HEAD][0])
    head_turn:angles(AXES[1],LIMITS[HEAD][1])
    head_tilt:angles(AXES[2],LIMITS[HEAD][2])
    chest_pitch:angles("Thorax pitch",LIMITS[CHEST][0])
    chest_turn:angles("Thorax turn",LIMITS[CHEST][1])
    chest_tilt:angles("Thorax tilt",LIMITS[CHEST][2])
    target_turn:angles("Target left / right",41.)
    target_height:angles("Target up / down",27.)
    speed:FloatProperty(name="Movement speed",min=.15,max=.50,default=.45,precision=2)
    loop:BoolProperty(name="Loop the sweep")
    case:EnumProperty(name="Guided review",items=CASES)
    note:StringProperty(name="Observation",maxlen=512)
    verdict:EnumProperty(name="Verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])


def arms(speed):
    return ArmMove(ElbowGoal(38.,-14.),ElbowGoal(49.,-12.),
                   ShoulderGoal(elevation_deg=106.,plane_deg=76.),ShoulderGoal(elevation_deg=101.),
                   speed=min(.4,speed))


def guide(case, speed):
    def command(n=ZERO,h=ZERO,c=ZERO,combined=False):
        return CervicalMove(n,h,c,speed),combined,None

    if case in ("pitch","turn","tilt"):
        index = ("pitch","turn","tilt").index(case)
        values = [0.,0.,0.]
        values[index] = LIMITS[HEAD][index]*.92
        return [command(h=tuple(values)),command(h=tuple(-x for x in values))]
    if case=="neck":
        return [command(n=(17.,6.,-4.)),command(n=(-15.,-7.,5.))]
    if case=="combined":
        return [command((15.,6.,-4.),(11.,17.,4.)),command((-6.,10.,6.),(-6.,22.,-5.))]
    if case=="aim":
        return [(None,False,(29.,15.)),(None,False,(-27.,-12.))]
    if case=="thorax":
        return [command((9.,9.,2.),(-9.,-13.,3.),(2.,7.,1.),True)]
    raise ValueError("Unknown review")


class Review:
    def __init__(self, ctx):
        self.motor = engine(SHOULDER.MODEL)
        self.model = self.motor.kinematics.anatomy
        self.surface = CervicalSurface(bpy.data.objects["body"],SHOULDER.rig())
        self.surface.shape.mute = True
        self.queue = []
        self.proof = None
        self.case = None
        self.trace = []
        self.point = None
        self.paused = False
        self.clock = monotonic()
        self.revision = -1
        self.upstream = None
        self.view = "quarter"
        self.redraws = 0
        self.skin_only = False
        self.status = "Neutral · select a movement"
        self.saved = ""
        try:
            self.apply(ctx)
            self.focus(ctx)
        except Exception:
            self.surface.close()
            raise

    def apply(self, ctx):
        self.surface.shape.value = 0.
        rig = SHOULDER.rig()
        mirror(rig,self.motor)
        pose = self.motor.state.pose.transforms
        pair = tuple(pose[k] for k in sorted(self.model.shoulders.preview))
        if pair!=self.upstream:
            SHOULDER.CORRECTIVE.update(ctx,neutral=pair==tuple(
                self.model.bind[k] for k in sorted(self.model.shoulders.preview)))
            self.upstream = pair
        ARM.SESSION.shape.update(ctx,self.model.goals(self.motor.state))
        self.surface.update(ctx,self.motor)
        ctx.view_layer.update()
        self.revision = self.motor.state.revision

    def focus(self,ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type=="VIEW_3D":
                camera = area.spaces.active.region_3d
                camera.view_location = SHOULDER.rig().matrix_world @ Vector((0.,-.015,1.501))
                camera.view_rotation = Vector(VIEWS[self.view]).to_track_quat("Z","Y")
                camera.view_distance = .54
                camera.view_perspective = "ORTHO"

    def wake(self):
        self.clock = monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.015)

    def submit(self,speed,request,combined=False,aim=None):
        point = None
        if aim is not None:
            point = self.model.target_point(*aim)
            n,h,_ = self.model.aim(point,self.motor.state)
            request = CervicalMove(n,h,speed=speed)
        extras = arms(speed).compile(self.motor).objectives if combined else ()
        move = request.compile(extras)
        result = self.motor.submit(OWNER,move)
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)
        self.point = point
        if self.case:
            self.trace.append({"objective":request.to_wire(),"target_rig_m":point,"with_both_arms":combined})
        self.status = "Moving"
        self.wake()

    def advance(self,ctx):
        now = monotonic()
        elapsed,self.clock = min(.05,max(0.,now-self.clock)),now
        if self.paused:
            return .08
        if not self.motor.active and self.queue:
            self.submit(ctx.scene.ues24.speed,*self.queue.pop(0))
        if self.motor.active:
            result = self.motor.tick(elapsed)
            if self.revision!=self.motor.state.revision:
                self.apply(ctx)
                self.redraws += 1
            error = "" if self.point is None else f" · aim error {self.model.error_deg(self.motor.state.pose.transforms,self.point):.2f}°"
            self.status = f"{result.status.title()} {result.progress:.0%}{error}"
            if result.status=="reached" and self.case:
                self.trace[-1]["motor"] = result.to_wire()
                self.trace[-1]["aim_error_deg"] = None if self.point is None else self.model.error_deg(
                    self.motor.state.pose.transforms,self.point)
            elif result.status in ("failed","cancelled"):
                self.queue.clear()
                self.case = None
            return 1/30
        if self.case:
            self.proof = {"case":self.case,"segments":list(self.trace),"revision":self.motor.state.revision}
            self.case = None
            self.status += " · guide complete"
            if ctx.scene.ues24.loop:
                self.queue = guide(self.proof["case"],ctx.scene.ues24.speed)
                self.case = self.proof["case"]
                self.trace.clear()
                return .8
        return None

    def record(self,s):
        proof = self.proof
        if proof is not None and (self.motor.active or proof["revision"]!=self.motor.state.revision
                                  or proof["case"]!=s.case):
            proof = None
        if proof is None and s.verdict!="NOT TESTED":
            raise ValueError("Complete the selected guide before recording PASS or FAIL")
        payload = read(REPORT) if REPORT.exists() else {
            "schema":"mk37.ues2.cervical_owner/1","publication_sha256":sha(PUBLISHED),"observations":[]}
        payload["observations"].append({"case":s.case,"verdict":s.verdict,"note":s.note,
            "recorded_utc":datetime.now(timezone.utc).isoformat(),"view":self.view,
            "skin_only":self.skin_only,"cervical_corrective_enabled":not self.surface.shape.mute,"trace":proof})
        atomic_json(REPORT,payload)
        self.saved = f"Saved {s.verdict} · {len(payload['observations'])} verdict(s)"


def tick():
    if CURRENT is None:
        return None
    try:
        interval = CURRENT.advance(bpy.context)
    except (ValueError,RuntimeError,PermissionError,LinAlgError) as exc:
        CURRENT.status = str(exc)
        CURRENT.queue.clear()
        CURRENT.case = None
        CURRENT.paused = True
        interval = None
    SHOULDER.redraw()
    return interval


class Command(bpy.types.Operator):
    bl_idname = "ues24.lab"
    bl_label = "Head and Neck Anatomy Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        settings,a = ctx.scene.ues24,self.action
        try:
            if a=="enter":
                if CURRENT or prior.CURRENT or prior.earlier.SESSION or ARM.SESSION:
                    raise ValueError("Exit the active review first")
                ARM.enter(ctx)
                try:
                    CURRENT = Review(ctx)
                except Exception:
                    ARM.leave(ctx)
                    raise
            elif CURRENT is None:
                return {"CANCELLED"}
            elif a=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.surface.close()
                CURRENT = None
                ARM.leave(ctx)
            elif a in VIEWS:
                CURRENT.view = a
                CURRENT.focus(ctx)
            elif a in ("skin","dressed"):
                CURRENT.skin_only = a=="skin"
                SHOULDER.display(ctx,CURRENT.skin_only)
            elif a=="compare":
                shape = CURRENT.surface.shape
                shape.mute = not shape.mute
                CURRENT.apply(ctx)
            elif a=="record":
                CURRENT.record(settings)
                self.report({"INFO"},CURRENT.saved)
            elif a=="pause":
                CURRENT.paused = not CURRENT.paused
                CURRENT.status = "Paused" if CURRENT.paused else "Resuming"
                CURRENT.wake()
            elif a=="cancel":
                CURRENT.case = CURRENT.proof = None
                CURRENT.queue.clear()
                CURRENT.paused = False
                CURRENT.motor.cancel(OWNER)
                CURRENT.wake()
            elif a=="aim":
                CURRENT.submit(settings.speed,None,aim=(settings.target_turn,settings.target_height))
                CURRENT.case = CURRENT.proof = None
                CURRENT.queue.clear()
                CURRENT.paused = False
            elif CURRENT.motor.active or CURRENT.queue:
                raise ValueError("Wait for the current segment or cancel")
            elif a in ("reset","review"):
                CURRENT.motor.reset(OWNER)
                CURRENT.apply(ctx)
                CURRENT.paused = False
                CURRENT.proof = CURRENT.point = None
                CURRENT.status = "Neutral"
                for joint in ("neck","head","chest"):
                    for axis in ("pitch","turn","tilt"):
                        setattr(settings,f"{joint}_{axis}",0.)
                if a=="review":
                    CURRENT.trace.clear()
                    CURRENT.case = settings.case
                    CURRENT.queue = guide(settings.case,settings.speed)
                    CURRENT.wake()
            elif a=="apply":
                items = [tuple(getattr(settings,f"{joint}_{axis}") for axis in ("pitch","turn","tilt"))
                         for joint in ("neck","head","chest")]
                CURRENT.submit(settings.speed,CervicalMove(*items,speed=settings.speed))
                CURRENT.proof = None
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError,LinAlgError,OSError) as exc:
            if CURRENT:
                CURRENT.status = str(exc)
            self.report({"WARNING"},str(exc))
            SHOULDER.redraw()
            return {"CANCELLED"}
        SHOULDER.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname = "UES24_PT_cervical"
    bl_label = "UES-2.4 Head and Neck Anatomy Lab"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Black Prince"
    bl_order = -25

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def button(layout,label,a):
            layout.operator(Command.bl_idname,text=label).action = a
        layout = self.layout
        if not CURRENT:
            button(layout,"Open Head and Neck Review","enter")
            return
        s = ctx.scene.ues24
        button(layout,"Exit Head and Neck Review","leave")
        layout.label(text=CURRENT.status)
        row = layout.row(align=True)
        for view in VIEWS:
            button(row,view.title(),view)
        row = layout.row(align=True)
        button(row,"Skin","skin")
        button(row,"Dressed","dressed")
        button(layout,"Disable experimental corrective" if not CURRENT.surface.shape.mute else "Try experimental corrective","compare")
        guide_box = layout.box()
        guide_box.prop(s,"case")
        button(guide_box,"Run Guided Sweep","review")
        guide_box.prop(s,"speed",slider=True)
        guide_box.prop(s,"loop")
        row = guide_box.row(align=True)
        button(row,"Resume" if CURRENT.paused else "Pause","pause")
        button(row,"Cancel","cancel")
        button(row,"Neutral","reset")
        guide_box.prop(s,"verdict")
        guide_box.prop(s,"note")
        button(guide_box,"Save Owner Verdict","record")
        if CURRENT.saved:
            guide_box.label(text=CURRENT.saved,icon="CHECKMARK")
        for joint,label in (("neck","Neck"),("head","Head"),("chest","Upper spine")):
            box = layout.box()
            k = f"joint.{joint}"
            values = decode(k,CURRENT.motor.state.joints[k].orientation_xyzw)
            box.label(text=f"{label} · current {values[0]:+.0f}° / {values[1]:+.0f}° / {values[2]:+.0f}°")
            for axis in ("pitch","turn","tilt"):
                box.prop(s,f"{joint}_{axis}",slider=True)
        button(layout,"Move to Joint Targets","apply")
        aim = layout.box()
        aim.prop(s,"target_turn",slider=True)
        aim.prop(s,"target_height",slider=True)
        button(aim,"Aim at Target","aim")


def main():
    def guard(original):
        def poll(cls,ctx):
            return CURRENT is None and original(ctx)
        return classmethod(poll)
    for group in (prior,prior.earlier,ARM):
        for cls in (group.Command,group.Panel):
            cls.poll = guard(cls.poll)
    prior.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues24 = PointerProperty(type=Settings)
    sys.modules["ues24_live"] = SimpleNamespace(current=lambda:CURRENT,report=REPORT,
        session_file=SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
