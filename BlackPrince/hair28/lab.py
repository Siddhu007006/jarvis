"""Operate and inspect springs in the same disposable Movement Lab."""
from datetime import datetime, timezone
from math import cos, sin, tau
import os
from pathlib import Path
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.hair28.dynamics import REGIONS,Settings,engine
from BlackPrince.hair28.publication import PUBLISHED
from BlackPrince.hair28.review_plan import CASES,GUIDES,Step
from BlackPrince.hand23.surface import mirror
from BlackPrince.oral27 import lab as prior
from BlackPrince.ues.publication import atomic_json,read,sha

FACE=prior.FACE
OWNER="ues28"
REPORT=Path(os.environ["BLACKPRINCE_UES28_OWNER"])/f"ues28-{uuid4().hex}.json"
VIEWS={"front":(0.,-1.,.05),"side":(1.,-.12,.06),"rear":(0.,1.,.04),"quarter":(.6,-1.,.07)}
CURRENT=None


class Controls(bpy.types.PropertyGroup):
    case:EnumProperty(name="Guided review",items=CASES)
    speed:FloatProperty(name="Movement speed",min=.15,max=.50,default=.37)
    gravity:FloatProperty(name="Gravity",min=.25,max=2.,default=1.)
    stiffness:FloatProperty(name="Stiffness",min=.25,max=2.,default=1.)
    elasticity:FloatProperty(name="Elasticity",min=0.,max=1.,default=.65)
    damping:FloatProperty(name="Damping",min=.25,max=2.,default=1.)
    force:FloatProperty(name="External force",min=0.,max=1.,default=0.)
    airflow:FloatProperty(name="Airflow",min=0.,max=1.,default=0.)
    direction:FloatProperty(name="Force direction (°)",min=-180.,max=180.,default=0.)
    region:EnumProperty(name="Hair section",items=[(r,r.title(),"") for r in ("all",*REGIONS)])
    enabled:BoolProperty(name="Physics",default=True)
    collision:BoolProperty(name="Proxy collision",default=True)
    yaw:FloatProperty(name="Head turn (°)",min=-27.,max=27.,default=0.)
    pitch:FloatProperty(name="Head pitch (°)",min=-17.,max=17.,default=0.)
    tilt:FloatProperty(name="Head tilt (°)",min=-10.,max=10.,default=0.)
    verdict:EnumProperty(name="Verdict",items=[(k,k.title(),"") for k in ("NOT TESTED","PASS","FAIL")])
    note:StringProperty(name="Observation",maxlen=512)


def settings(p):
    return Settings(**{field:getattr(p,field) for field in Settings.__dataclass_fields__})


class Review(prior.Review):
    def __init__(self,ctx):
        super().__init__(ctx)
        self.motor=engine(FACE.HEAD.SHOULDER.MODEL)
        self.model=self.motor.kinematics.anatomy
        self.closeup=False
        self.overlay=None
        self.live=False
        self.step=None
        self.wait=0.
        self.saved=""
        self.status="Neutral hairstyle"
        self.apply(ctx)
        self.focus(ctx)

    def focus(self,ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type=="VIEW_3D":
                camera=area.spaces.active.region_3d
                camera.view_location=Vector((0.,-.01,1.604 if getattr(self,"closeup",False) else 1.56))
                camera.view_rotation=Vector(VIEWS[self.view]).to_track_quat("Z","Y")
                camera.view_distance=.48 if getattr(self,"closeup",False) else .72
                camera.view_perspective="ORTHO"

    def apply(self,ctx):
        if not hasattr(self.motor,"rig_frame"):
            return super().apply(ctx)
        mirror(self.rig,self.motor.rig_frame())
        self.surface.update(self.motor)
        ctx.view_layer.update()
        self.updates+=1

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.015)

    def start(self,ctx,kind):
        p=ctx.scene.ues28
        self.queue.clear()
        self.step=None
        self.proof=None
        self.trace.clear()
        self.case=p.case if kind=="guide" else "live"
        self.wait=0.
        self.paused=False
        self.live=True
        if kind=="guide":
            self.motor.settings=settings(p)
            self.motor.reset(OWNER)
            self.apply(ctx)
            self.queue=list(GUIDES[p.case])
        else:
            self.queue=[Step((0.,0.,0.),(p.pitch,p.yaw,p.tilt),hold=1.)]
            if self.motor.active:
                # A live target uses the motor's already-certified retarget path.
                self.submit_step(ctx)
        self.wake()

    def submit_step(self,ctx):
        p=ctx.scene.ues28
        self.step=self.queue.pop(0)
        self.motor.settings=self.step.settings(settings(p))
        command=self.step.move(self.model,p.speed)
        result=self.motor.submit(OWNER,command)
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)
        self.trace.append({"command_id":command.command_id,
             "target":{"neck":self.step.neck,"head":self.step.head,"chest":self.step.chest},
             "settings":self.motor.settings.to_wire(),"peak_mm":0.,"proxy_attempts":0,
             "maximum_residual_mm":0.,"physics_updates":0})

    def advance(self,ctx):
        now=monotonic()
        gap,self.clock=now-self.clock,now
        if self.paused:
            return .08
        current=settings(ctx.scene.ues28)
        if not self.motor.active and self.queue and self.step is None:
            self.submit_step(ctx)
        self.motor.settings=self.step.settings(current) if self.step else current
        result=self.motor.tick(min(.25,gap))
        self.apply(ctx)
        metrics=self.motor.frame.feedback
        if self.step:
            row=self.trace[-1]
            row["physics_updates"]+=1
            row["peak_mm"]=max(row["peak_mm"],*metrics["deflection_mm"].values())
            row["proxy_attempts"]+=metrics["proxy_contacts"]
            row["maximum_residual_mm"]=max(row["maximum_residual_mm"],*metrics["residual_proxy_mm"].values())
            if self.motor.active:
                self.status=f"Moving {result.progress:.0%}"
            elif result.status=="reached":
                self.status="Holding while hair settles"
                self.wait+=min(gap,.05)
                if self.wait>=self.step.hold:
                    row["motor"]=result.to_wire()
                    row["held_feedback"]=metrics
                    self.step=None
                    self.wait=0.
                    if not self.queue:
                        self.proof={"id":uuid4().hex,"case":self.case,"segments":list(self.trace),
                                    "body_revision":self.motor.state.revision}
                        self.status="Guide complete · final pose held"
            else:
                self.step=None
                self.queue.clear()
                self.status=result.status
        elif not self.motor.active and result.status=="cancelled":
            self.status="Movement cancelled · hair settling"
        return 1./30. if self.live or self.motor.active else None

    def record_stage(self,ctx):
        p=ctx.scene.ues28
        proof=self.proof
        if proof and (proof["case"] not in (p.case,"live") or self.motor.active or self.step or self.queue
                or proof["body_revision"]!=self.motor.state.revision):
            proof=None
        if not proof and p.verdict!="NOT TESTED":
            raise ValueError("Finish the selected movement before saving a verdict")
        data=read(REPORT) if REPORT.exists() else {"schema":"mk37.ues2.hair_owner/1",
                  "publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":proof["case"] if proof else p.case,"verdict":p.verdict,
                     "note":p.note,"recorded_utc":datetime.now(timezone.utc).isoformat(),
                     "view":self.view,"closeup":self.closeup,"proxy_overlay":self.overlay is not None,
                     "inspection_settings":settings(p).to_wire(),"trace":proof})
        atomic_json(REPORT,data)
        self.saved=f"Saved {p.verdict} · {len(data['observations'])} verdict(s)"

    def close(self):
        if getattr(self,"overlay",None):
            bpy.types.SpaceView3D.draw_handler_remove(self.overlay,"WINDOW")
            self.overlay=None
        super().close()


def draw_proxies(review):
    if CURRENT is not review:
        return
    m=review.rig.matrix_world
    frame=review.motor.frame
    shader=gpu.shader.from_builtin("UNIFORM_COLOR")
    lines=[]
    for _,a,b,radius in frame.colliders:
        a,b=Vector(a),Vector(b)
        axis=b-a
        axis=axis.normalized() if axis.length>1.e-8 else Vector((0.,0.,1.))
        u=axis.orthogonal().normalized()
        v=axis.cross(u).normalized()
        for j in range(12):
            x,y=(tau*j/12.,tau*(j+1)/12.)
            d=(u*cos(x)+v*sin(x))*radius
            e=(u*cos(y)+v*sin(y))*radius
            lines.extend((m@(a+d),m@(a+e),m@(b+d),m@(b+e)))
            if j%3==0:
                lines.extend((m@(a+d),m@(b+d)))
    shader.bind()
    shader.uniform_float("color",(.33,.86,1.,.8))
    batch_for_shader(shader,"LINES",{"pos":lines}).draw(shader)
    shader.uniform_float("color",(1.,.36,.18,1.))
    sample=[m@Vector(x) for row in zip(frame.roots,frame.points) for x in row]
    batch_for_shader(shader,"LINES",{"pos":sample}).draw(shader)


def tick():
    if CURRENT is None:
        return None
    try:
        delay=CURRENT.advance(bpy.context)
    except (ValueError,RuntimeError,PermissionError) as e:
        CURRENT.status=str(e)
        CURRENT.queue.clear()
        CURRENT.proof=None
        delay=None
    FACE.HEAD.SHOULDER.redraw()
    return delay


class Command(bpy.types.Operator):
    bl_idname="ues28.lab"
    bl_label="Hair and Scalp Dynamics Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return FACE.HEAD.SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        p=ctx.scene.ues28
        action=self.action
        try:
            if action=="enter":
                if CURRENT or FACE.ARM.SESSION:
                    raise ValueError("Exit the active anatomy review first")
                FACE.ARM.enter(ctx)
                try:
                    CURRENT=Review(ctx)
                except BaseException:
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
            elif action=="closeup":
                CURRENT.closeup=not CURRENT.closeup
                CURRENT.focus(ctx)
            elif action=="overlay":
                if CURRENT.overlay is None:
                    CURRENT.overlay=bpy.types.SpaceView3D.draw_handler_add(draw_proxies,(CURRENT,),"WINDOW","POST_VIEW")
                else:
                    bpy.types.SpaceView3D.draw_handler_remove(CURRENT.overlay,"WINDOW")
                    CURRENT.overlay=None
            elif action=="record":
                CURRENT.record_stage(ctx)
                self.report({"INFO"},CURRENT.saved)
            elif action=="pause":
                CURRENT.paused=not CURRENT.paused
                CURRENT.status="Paused" if CURRENT.paused else "Resuming"
                CURRENT.wake()
            elif action=="physics":
                p.enabled=not p.enabled
                CURRENT.motor.settings=settings(p)
                CURRENT.motor.tick(0.)
                CURRENT.apply(ctx)
                CURRENT.wake()
            elif action=="preview":
                CURRENT.live=True
                CURRENT.wake()
            elif action=="cancel":
                CURRENT.queue.clear()
                CURRENT.case=CURRENT.proof=CURRENT.step=None
                CURRENT.paused=False
                if CURRENT.motor.active:
                    CURRENT.motor.cancel(OWNER)
                CURRENT.status="Stopping movement"
                CURRENT.wake()
            elif action=="reset":
                if CURRENT.motor.active:
                    raise ValueError("Cancel the movement and let it stop before reset")
                CURRENT.live=False
                CURRENT.queue.clear()
                CURRENT.step=CURRENT.proof=None
                CURRENT.paused=False
                p.airflow=p.force=0.
                p.gravity=p.stiffness=p.damping=1.
                p.elasticity=.65
                p.pitch=p.yaw=p.tilt=0.
                CURRENT.motor.settings=settings(p)
                CURRENT.motor.reset(OWNER)
                CURRENT.apply(ctx)
                CURRENT.status="Neutral hairstyle"
            elif action=="target" or action=="guide" and not CURRENT.motor.active:
                CURRENT.start(ctx,action)
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError,OSError) as e:
            if CURRENT:
                CURRENT.status=str(e)
            self.report({"WARNING"},str(e))
            return {"CANCELLED"}
        finally:
            FACE.HEAD.SHOULDER.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES28_PT_hair"
    bl_label="UES-2.8 Hair and Scalp Dynamics Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"
    bl_order=-31

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def btn(layout,text,action):
            layout.operator(Command.bl_idname,text=text).action=action
        p=ctx.scene.ues28
        layout=self.layout
        if CURRENT is None:
            btn(layout,"Open Hair Dynamics Lab","enter")
            return
        btn(layout,"Exit Hair Dynamics Lab","leave")
        layout.label(text=CURRENT.status)
        row=layout.row(align=True)
        for v in VIEWS:
            btn(row,v.title(),v)
        row=layout.row(align=True)
        btn(row,"Wider view" if CURRENT.closeup else "Hair close-up","closeup")
        btn(row,"Hide proxies" if CURRENT.overlay else "Show proxies","overlay")
        guides=layout.box()
        guides.prop(p,"case",text="")
        guides.prop(p,"speed",slider=True)
        btn(guides,"Run Guide","guide")
        row=guides.row(align=True)
        btn(row,"Resume" if CURRENT.paused else "Pause","pause")
        btn(row,"Cancel","cancel")
        btn(row,"Reset","reset")
        btn(guides,"Compare rigid hair" if p.enabled else "Enable physics","physics")
        physics=layout.box()
        for k in ("region","gravity","stiffness","elasticity","damping","force","airflow","direction","collision"):
            physics.prop(p,k,slider=k not in ("collision","region"))
        btn(physics,"Preview Current Forces","preview")
        f=CURRENT.motor.frame.feedback
        physics.label(text=f"Peak offset {max(f['deflection_mm'].values()):.1f} mm · Projections {f['proxy_contacts']}")
        move=layout.box()
        for k in ("yaw","pitch","tilt"):
            move.prop(p,k,slider=True)
        btn(move,"Move Head to Target","target")
        report=layout.box()
        report.prop(p,"verdict")
        report.prop(p,"note")
        btn(report,"Save Owner Verdict","record")
        if CURRENT.saved:
            report.label(text=CURRENT.saved,icon="CHECKMARK")


def main():
    def guard(original):
        def poll(cls,ctx):
            return CURRENT is None and original(ctx)
        return classmethod(poll)
    r2=prior.prior
    for module in (prior,r2,r2.prior,FACE,FACE.prior,FACE.HEAD,FACE.HEAD.prior,FACE.HEAD.prior.earlier,FACE.ARM):
        for cls in (module.Command,module.Panel):
            cls.poll=guard(cls.poll)
    prior.main()
    for cls in (Controls,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues28=PointerProperty(type=Controls)
    sys.modules["ues28_live"]=SimpleNamespace(current=lambda:CURRENT,report=REPORT,
                  session_file=FACE.HEAD.SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
