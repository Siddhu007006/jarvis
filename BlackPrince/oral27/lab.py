"""Native oral review in the disposable full-character Movement Lab."""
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

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from BlackPrince.face26r2 import lab as prior
from BlackPrince.oral27.profile import LABELS, UNSIGNED, OralGoal, OralMove, engine
from BlackPrince.oral27.publication import PUBLISHED
from BlackPrince.oral27.review_plan import CASES, compiled, plan
from BlackPrince.oral27.surface import OralSurface
from BlackPrince.ues.publication import atomic_json,read,sha

FACE = prior.FACE
OWNER = "ues27"
REPORT = Path(os.environ["BLACKPRINCE_UES27_OWNER"])/f"ues27-{uuid4().hex}.json"
VIEWS = {"front": (0.,-1.,.02), "side": (1.,-.17,.06), "quarter": (.52,-1.,.04),
         "cavity": (.24,-1.,-.32)}
CURRENT = None


class Settings(bpy.types.PropertyGroup):
    case: EnumProperty(name="Guided review", items=CASES)
    speed: FloatProperty(name="Movement speed", min=.15,max=.50,default=.41)
    intensity: FloatProperty(name="Intensity", min=.20,max=1.,default=1.,subtype="FACTOR")
    channel: EnumProperty(name="Isolated control",items=[(k,v,"") for k,v in LABELS.items()])
    amount: FloatProperty(name="Target",min=-1.,max=1.,default=.8)
    manual: BoolProperty(name="Combined controls")
    verdict: EnumProperty(name="Verdict",items=[(k,k.title(),"") for k in ("NOT TESTED","PASS","FAIL")])
    note: StringProperty(name="Observation", maxlen=512)


for k,v in LABELS.items():
    Settings.__annotations__[k] = FloatProperty(name=v,min=0. if k in UNSIGNED else -1.,max=1.)


class Review(FACE.Review):
    def __init__(self,ctx):
        super().__init__(ctx)
        try:
            self.motor=engine(FACE.HEAD.SHOULDER.MODEL)
            self.model=self.motor.kinematics.anatomy
            self.surface.close()
            self.surface=OralSurface(self.skin)
            self.next_at=0.
            self.mode=""
            self.status="Neutral mouth"
            self.apply(ctx)
        except BaseException:
            self.close()
            raise

    def focus(self,ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type=="VIEW_3D":
                camera=area.spaces.active.region_3d
                camera.view_location=Vector((0.,-.093,1.495))
                camera.view_rotation=Vector(VIEWS[self.view]).to_track_quat("Z","Y")
                camera.view_distance=.21
                camera.view_perspective="ORTHO"

    def apply(self,ctx):
        super().apply(ctx)
        if hasattr(self.model,"oral_feedback"):
            self.achieved=self.model.oral_feedback(self.motor.state)

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.016)

    def start(self,ctx,mode):
        settings=ctx.scene.ues27
        if mode=="guide":
            queue=plan(settings.case,settings.intensity,settings.speed)
            case=settings.case
        else:
            if mode=="isolated":
                if settings.channel in UNSIGNED and settings.amount<0:
                    raise ValueError("Select a positive target for this control")
                # A modest jaw opening makes tongue deformation visible in isolation.
                values={"opening":.66} if settings.channel in ("extension","tip","body","curl","tongue_side") else {}
                values[settings.channel]=settings.amount
                case=settings.channel
            else:
                values={k:getattr(settings,k) for k in LABELS}
                case="combined"
            queue=[(OralMove(OralGoal(**values),settings.speed),None,None,None)]
        if mode=="guide":
            self.motor.reset(OWNER)
        self.surface.neutral_oral=False
        self.apply(ctx)
        self.proof=None
        self.trace.clear()
        self.paused=False
        self.next_at=0.
        self.mode,self.case,self.queue=mode,case,queue
        self.wake()

    def advance(self,ctx):
        now=monotonic()
        dt,self.clock=min(.05,now-self.clock),now
        if self.paused:
            return .08
        if self.motor.active:
            result=self.motor.tick(dt)
            self.apply(ctx)
            self.status=f"{result.status.title()} {result.progress:.0%}"
            if result.status=="reached" and self.case:
                self.trace[-1].update(motor=result.to_wire(),feedback=self.achieved,landmarks=self.surface.metrics)
                self.next_at=now+.38
            elif result.status in ("failed","cancelled"):
                self.case=None
                self.queue.clear()
            return 1./30.
        if self.queue:
            if now<self.next_at:
                return .05
            entry=self.queue.pop(0)
            result=self.motor.submit(OWNER,compiled(entry,self.model))
            if result.status!="accepted":
                raise ValueError(result.reason or result.status)
            self.trace.append({"oral":entry[0].to_wire(),"face":entry[1].to_wire() if entry[1] else None,
                               "eyes":entry[2].to_wire() if entry[2] else None,
                               "head":entry[3].to_wire() if entry[3] else None})
            return 1./30.
        if self.case:
            self.proof={"id":uuid4().hex,"case":self.case,"mode":self.mode,"segments":list(self.trace),
                        "revision":self.motor.state.revision}
            self.case=None
            self.status="Pose held for inspection"
        return None

    def record_stage(self,ctx):
        s=ctx.scene.ues27
        proof=self.proof
        if proof:
            selection={"guide":s.case,"isolated":s.channel,"manual":"combined"}[proof["mode"]]
            if (selection!=proof["case"] or self.motor.active or self.queue
                    or proof["revision"]!=self.motor.state.revision
                    or any(x["motor"]["status"]!="reached" for x in proof["segments"])):
                proof=None
        if not proof and s.verdict!="NOT TESTED":
            raise ValueError("Complete the selected movement before saving a verdict")
        data=read(REPORT) if REPORT.exists() else {"schema":"mk37.ues2.oral_owner/1",
                    "publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":proof["case"] if proof else s.case,"verdict":s.verdict,
                "note":s.note,"recorded_utc":datetime.now(timezone.utc).isoformat(),"view":self.view,
                "hair_hidden":self.hair_hidden,"oral_comparison":self.surface.neutral_oral,"trace":proof})
        atomic_json(REPORT,data)
        self.saved=f"Saved {s.verdict} · {len(data['observations'])} verdict(s)"


def tick():
    if CURRENT is None:
        return None
    try:
        delay=CURRENT.advance(bpy.context)
    except (ValueError,RuntimeError,PermissionError) as e:
        CURRENT.status=str(e)
        CURRENT.queue.clear()
        CURRENT.case=CURRENT.proof=None
        delay=None
    FACE.HEAD.SHOULDER.redraw()
    return delay


class Command(bpy.types.Operator):
    bl_idname="ues27.lab"
    bl_label="Oral Anatomy Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return FACE.HEAD.SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        action=self.action
        try:
            if action=="enter":
                if CURRENT or prior.CURRENT or prior.prior.CURRENT or FACE.CURRENT or FACE.ARM.SESSION:
                    raise ValueError("Exit the active anatomy review first")
                FACE.ARM.enter(ctx)
                try:
                    CURRENT=Review(ctx)
                except Exception:
                    FACE.ARM.leave(ctx)
                    raise
            elif CURRENT is None:
                return {"CANCELLED"}
            elif action=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.close()
                CURRENT=None
                FACE.ARM.leave(ctx)
            elif action in VIEWS:
                CURRENT.view=action
                CURRENT.focus(ctx)
            elif action=="hair":
                CURRENT.hair_hidden=not CURRENT.hair_hidden
                CURRENT.hair.hide_set(CURRENT.hair_hidden or CURRENT.hair_was_hidden,view_layer=CURRENT.view_layer)
            elif action=="record":
                CURRENT.record_stage(ctx)
                self.report({"INFO"},CURRENT.saved)
            elif action=="pause":
                CURRENT.paused=not CURRENT.paused
                CURRENT.status="Paused" if CURRENT.paused else "Resuming"
                CURRENT.wake()
            elif action in ("reset","cancel"):
                CURRENT.queue.clear()
                CURRENT.case=CURRENT.proof=None
                CURRENT.paused=False
                CURRENT.surface.neutral_oral=False
                if action=="reset":
                    CURRENT.motor.reset(OWNER)
                    CURRENT.apply(ctx)
                    CURRENT.status="Neutral mouth"
                else:
                    CURRENT.motor.cancel(OWNER)
                    CURRENT.status="Stopping movement"
                    CURRENT.wake()
            elif CURRENT.motor.active or CURRENT.queue:
                raise ValueError("Wait for the pose to settle or cancel the current sweep")
            elif action=="compare":
                CURRENT.surface.neutral_oral=not CURRENT.surface.neutral_oral
                CURRENT.apply(ctx)
            elif action in ("guide","isolated","manual"):
                CURRENT.start(ctx,action)
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError,OSError) as exc:
            if CURRENT:
                CURRENT.status=str(exc)
            self.report({"WARNING"},str(exc))
            return {"CANCELLED"}
        finally:
            FACE.HEAD.SHOULDER.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES27_PT_oral"
    bl_label="UES-2.7 Oral Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"
    bl_order=-30

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def btn(layout,text,action):
            layout.operator(Command.bl_idname,text=text).action=action
        layout=self.layout
        if not CURRENT:
            btn(layout,"Open Oral Anatomy Lab","enter")
            return
        s=ctx.scene.ues27
        btn(layout,"Exit Oral Anatomy Lab","leave")
        layout.label(text=CURRENT.status)
        row=layout.row(align=True)
        for view in VIEWS:
            btn(row,view.title(),view)
        btn(layout,"Show Hair" if CURRENT.hair_hidden else "Hide Hair","hair")
        box=layout.box()
        box.prop(s,"case",text="")
        box.prop(s,"intensity",slider=True)
        box.prop(s,"speed",slider=True)
        btn(box,"Run Guide","guide")
        row=box.row(align=True)
        btn(row,"Resume" if CURRENT.paused else "Pause","pause")
        btn(row,"Cancel","cancel")
        btn(row,"Reset","reset")
        btn(box,"Restore Held Mouth" if CURRENT.surface.neutral_oral else "Compare Neutral Mouth","compare")
        box=layout.box()
        box.prop(s,"channel",text="")
        box.prop(s,"amount",slider=True)
        btn(box,"Move Selected Control","isolated")
        f=CURRENT.achieved
        box.label(text=f"Requested {f['requested'][s.channel]:+.0%} · Achieved {f['effective'][s.channel]:+.0%}")
        m=CURRENT.surface.metrics
        box.label(text=f"Lip gap {m['centre_lip_gap_mm']:.1f} mm · Lower teeth {m['lower_teeth_xyz_mm'][2]:+.1f} mm Z")
        box.label(text=f"Tongue front {m['tongue_front_y_mm']:.1f} mm Y")
        box.prop(s,"manual")
        if s.manual:
            for name in LABELS:
                box.prop(s,name,slider=True)
            btn(box,"Apply Combined Target","manual")
        box=layout.box()
        box.prop(s,"verdict")
        box.prop(s,"note")
        btn(box,"Save Owner Verdict","record")
        if CURRENT.saved:
            box.label(text=CURRENT.saved,icon="CHECKMARK")


def main():
    def guard(original):
        def poll(cls,ctx):
            return CURRENT is None and original(ctx)
        return classmethod(poll)
    for module in (prior,prior.prior,FACE,FACE.prior,FACE.HEAD,FACE.HEAD.prior,FACE.HEAD.prior.earlier,FACE.ARM):
        for cls in (module.Command,module.Panel):
            cls.poll=guard(cls.poll)
    prior.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues27=PointerProperty(type=Settings)
    sys.modules["ues27_live"]=SimpleNamespace(current=lambda:CURRENT,report=REPORT,
                    session_file=FACE.HEAD.SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
