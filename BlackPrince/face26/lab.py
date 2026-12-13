"""Face-only review entry point in the existing full-character Movement Lab."""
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

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25 import lab as prior
from BlackPrince.eye25.profile import EyeGoal, OcularMove
from BlackPrince.face26.profile import FaceMove, FaceSide, LABELS, SIDES, engine
from BlackPrince.face26.publication import PUBLISHED
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.ues.publication import atomic_json, read, sha

HEAD=prior.prior
ARM=HEAD.ARM
REPORT=Path(os.environ["BLACKPRINCE_UES26_OWNER"])/f"ues26-{uuid4().hex}.json"
OWNER="ues26"
VIEWS={"front":(0.,-1.,.0),"side":(1.,-.18,.05),"quarter":(.52,-1.,.07)}
CASES=(
    ("brow_raise","Inner and outer brow raise","Compare medial brow and tail motion"),
    ("brow_lower","Lower and draw brows inward","Compare lower and medial pull"),
    ("orbital","Cheek raise and periocular tightening","Watch the lower eye rim and outer cheek"),
    ("midface","Cheek compression and nasal bridge","Compare inward and lateral movement on either side"),
    ("ocular","Face with gaze and eyelids","Inspect the lids and eyelashes at the same pose"),
    ("head","Face with head and neck","Compare the asymmetric shape while the head changes"),
)
CURRENT=None


class Settings(bpy.types.PropertyGroup):
    side:EnumProperty(name="Apply to",items=[(s,s.title(),"") for s in ("both",*SIDES)])
    case:EnumProperty(name="Guided case",items=CASES)
    speed:FloatProperty(name="Movement speed",min=.15,max=.50,default=.4,precision=2)
    loop:BoolProperty(name="Loop guide")
    gaze:FloatProperty(name="Eye turn (°)",min=-9.,max=9.,default=0.)
    lid:FloatProperty(name="Lid closure",min=0.,max=1.,subtype="FACTOR")
    head_turn:FloatProperty(name="Head turn (°)",min=-24.,max=24.,default=0.)
    neck_tilt:FloatProperty(name="Neck tilt (°)",min=-10.,max=10.,default=0.)
    verdict:EnumProperty(name="Verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])
    note:StringProperty(name="Observation",maxlen=512)


for field,label in LABELS.items():
    Settings.__annotations__[field]=FloatProperty(name=label,min=0.,max=1.,subtype="FACTOR")


def guide(case,speed):
    zero=FaceSide()

    def task(left=zero,right=zero,eyes=None,head=None):
        return FaceMove(left,right,speed),eyes,head

    if case=="brow_raise":
        return [task(FaceSide(inner_raise=.95),FaceSide(inner_raise=.95)),
                task(FaceSide(outer_raise=.95),FaceSide(outer_raise=.95)),
                task(FaceSide(inner_raise=.86),FaceSide(outer_raise=.86))]
    if case=="brow_lower":
        return [task(FaceSide(brow_lower=.92),FaceSide(brow_lower=.92)),
                task(FaceSide(brow_draw=.92),FaceSide(brow_draw=.92)),
                task(FaceSide(brow_lower=.8,brow_draw=.7),zero)]
    if case=="orbital":
        return [task(FaceSide(cheek_raise=.97),FaceSide(cheek_raise=.97)),
                task(FaceSide(orbital_tighten=.9),FaceSide(cheek_raise=.72)),task()]
    if case=="midface":
        return [task(FaceSide(cheek_compress=.95),FaceSide(cheek_lateral=.9)),
                task(FaceSide(cheek_lateral=.85,nose_wrinkle=.95),FaceSide(cheek_compress=.85,nose_wrinkle=.9))]
    if case=="ocular":
        eyes=OcularMove(EyeGoal(5.,-2.,.72),EyeGoal(5.,-2.,.28))
        return [task(FaceSide(cheek_raise=.95,orbital_tighten=.8,inner_raise=.72),
                     FaceSide(outer_raise=.9,cheek_compress=.8),eyes),
                task(FaceSide(cheek_raise=.6),FaceSide(nose_wrinkle=.8),
                     OcularMove(EyeGoal(-4.,3.,.2),EyeGoal(-4.,3.,.1)))]
    if case=="head":
        face=(FaceSide(inner_raise=.85,cheek_raise=.9),FaceSide(outer_raise=.7,brow_draw=.8))
        return [task(*face,head=CervicalMove((3.,-4.,-2.),(5.,-8.,3.))),
                task(*face,head=CervicalMove((4.,5.,1.),(-3.,12.,-2.)))]
    raise ValueError("Unknown facial review")


class Review:
    def __init__(self,ctx):
        self.motor=engine(HEAD.SHOULDER.MODEL)
        self.model=self.motor.kinematics.anatomy
        self.rig=HEAD.SHOULDER.rig()
        self.skin=bpy.data.objects["body"]
        self.surface=FacialSurface(self.skin)
        self.shading=[]
        self.material_nodes=[]
        self.queue,self.trace=[],[]
        self.case=self.proof=None
        self.clock=monotonic()
        self.paused=False
        self.status="Neutral face"
        self.saved=""
        self.view="front"
        self.updates=0
        self.hair=bpy.data.objects["hair"]
        self.hair_was_hidden=self.hair.hide_get(view_layer=ctx.view_layer)
        self.hair_hidden=False
        self.view_layer=ctx.view_layer
        try:
            for area in ctx.screen.areas if ctx.screen else ():
                if area.type=="VIEW_3D":
                    shade=area.spaces.active.shading
                    self.shading.append((shade,shade.type,shade.color_type))
                    shade.type="SOLID"
                    shade.color_type="TEXTURE"
            for material in self.skin.data.materials:
                if material and material.node_tree:
                    nodes=material.node_tree.nodes
                    image=next((n for n in nodes if n.type=="TEX_IMAGE" and n.image),None)
                    if image:
                        self.material_nodes.append((nodes,nodes.active))
                        nodes.active=image
            self.apply(ctx)
            self.focus(ctx)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.surface.close()
        self.hair.hide_set(self.hair_was_hidden,view_layer=self.view_layer)
        for shade,t,c in self.shading:
            shade.type=t
            shade.color_type=c
        for nodes,active in self.material_nodes:
            nodes.active=active

    def focus(self,ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type=="VIEW_3D":
                camera=area.spaces.active.region_3d
                camera.view_location=Vector((0.,-.065,1.556))
                camera.view_rotation=Vector(VIEWS[self.view]).to_track_quat("Z","Y")
                camera.view_distance=.30
                camera.view_perspective="ORTHO"

    def apply(self,ctx):
        mirror(self.rig,self.motor)
        self.surface.update(self.motor)
        ctx.view_layer.update()
        self.feedback=self.model.facial_feedback(self.motor.state)
        self.updates+=1

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.012)

    def submit(self,move,eyes=None,head=None):
        extras=() if head is None else head.compile().objectives
        if eyes is not None:
            extras=eyes.compile(self.model,extras).objectives
        result=self.motor.submit(OWNER,move.compile(extras))
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)
        if self.case:
            self.trace.append({"face":move.to_wire(),"ocular":None if eyes is None else eyes.to_wire(),
                               "cervical":None if head is None else head.to_wire()})
        self.status="Moving"
        self.wake()

    def advance(self,ctx):
        now=monotonic()
        dt,self.clock=min(.05,now-self.clock),now
        if self.paused:
            return .08
        if not self.motor.active and self.queue:
            self.submit(*self.queue.pop(0))
        if self.motor.active:
            result=self.motor.tick(dt)
            self.apply(ctx)
            self.status=f"{result.status.title()} {result.progress:.0%}"
            if self.case and result.status=="reached":
                self.trace[-1].update(motor=result.to_wire(),activation=self.feedback,
                                      local_peak_mm=self.surface.applied_max_mm)
            elif result.status in ("cancelled","failed"):
                self.case=None
                self.queue.clear()
            return 1/30
        if self.case:
            self.proof={"case":self.case,"segments":list(self.trace),"revision":self.motor.state.revision}
            self.case=None
            self.status="Guide complete"
            if ctx.scene.ues26.loop:
                self.start(ctx)
                return .7
        return None

    def start(self,ctx):
        self.motor.reset(OWNER)
        self.apply(ctx)
        self.proof=None
        self.trace.clear()
        settings=ctx.scene.ues26
        self.case=settings.case
        self.queue=guide(settings.case,settings.speed)
        self.wake()

    def record(self,s):
        proof=self.proof
        if proof and (proof["case"]!=s.case or self.motor.active or proof["revision"]!=self.motor.state.revision):
            proof=None
        if proof is None and s.verdict!="NOT TESTED":
            raise ValueError("Finish the selected guide before assigning PASS or FAIL")
        data=read(REPORT) if REPORT.exists() else {"schema":"mk37.ues2.facial_owner/1",
                      "publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":s.case,"verdict":s.verdict,"note":s.note,
              "recorded_utc":datetime.now(timezone.utc).isoformat(),"trace":proof,"view":self.view,
              "corrective_enabled":self.surface.corrective})
        atomic_json(REPORT,data)
        self.saved=f"Saved {s.verdict} · {len(data['observations'])} verdict(s)"


def tick():
    if CURRENT is None:
        return None
    try:
        result=CURRENT.advance(bpy.context)
    except (ValueError,RuntimeError,PermissionError) as exc:
        CURRENT.status=str(exc)
        CURRENT.queue.clear()
        CURRENT.case=None
        result=None
    HEAD.SHOULDER.redraw()
    return result


class Command(bpy.types.Operator):
    bl_idname="ues26.lab"
    bl_label="Facial Anatomy Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return HEAD.SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        s=ctx.scene.ues26
        action=self.action
        try:
            if action=="enter":
                if CURRENT or prior.CURRENT or HEAD.CURRENT or ARM.SESSION:
                    raise ValueError("Exit the active review first")
                ARM.enter(ctx)
                try:
                    CURRENT=Review(ctx)
                except Exception:
                    ARM.leave(ctx)
                    raise
            elif not CURRENT:
                return {"CANCELLED"}
            elif action=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.close()
                CURRENT=None
                ARM.leave(ctx)
            elif action in VIEWS:
                CURRENT.view=action
                CURRENT.focus(ctx)
            elif action=="compare":
                CURRENT.surface.corrective=not CURRENT.surface.corrective
                CURRENT.apply(ctx)
            elif action=="hair":
                CURRENT.hair_hidden=not CURRENT.hair_hidden
                CURRENT.hair.hide_set(CURRENT.hair_hidden or CURRENT.hair_was_hidden,
                                      view_layer=CURRENT.view_layer)
            elif action=="record":
                CURRENT.record(s)
                self.report({"INFO"},CURRENT.saved)
            elif action=="pause":
                CURRENT.paused=not CURRENT.paused
                CURRENT.status="Paused" if CURRENT.paused else "Resuming"
                CURRENT.wake()
            elif action=="cancel":
                CURRENT.proof=CURRENT.case=None
                CURRENT.queue.clear()
                CURRENT.paused=False
                CURRENT.motor.cancel(OWNER)
                CURRENT.wake()
            elif CURRENT.motor.active or CURRENT.queue:
                raise ValueError("Wait for the current segment or cancel")
            elif action=="review":
                CURRENT.paused=False
                CURRENT.start(ctx)
            elif action=="reset":
                CURRENT.motor.reset(OWNER)
                CURRENT.apply(ctx)
                CURRENT.proof=None
                CURRENT.status="Neutral face"
                for name in (*LABELS,"gaze","lid","head_turn","neck_tilt"):
                    setattr(s,name,0.)
            elif action in ("apply","combined"):
                chosen=FaceSide(**{name:getattr(s,name) for name in LABELS})
                move=FaceMove(*(chosen if s.side in ("both",side) else None for side in SIDES),speed=s.speed)
                if action=="combined":
                    eye=EyeGoal(s.gaze,0.,s.lid)
                    CURRENT.submit(move,OcularMove(eye,eye,fixation=False),
                                   CervicalMove((0.,0.,s.neck_tilt),(0.,s.head_turn,0.)))
                else:
                    CURRENT.submit(move)
                CURRENT.proof=None
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError,OSError) as exc:
            if CURRENT:
                CURRENT.status=str(exc)
            self.report({"WARNING"},str(exc))
            HEAD.SHOULDER.redraw()
            return {"CANCELLED"}
        HEAD.SHOULDER.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES26_PT_face"
    bl_label="UES-2.6 Facial Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"
    bl_order=-27

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def button(box,title,action):
            box.operator(Command.bl_idname,text=title).action=action
        layout=self.layout
        if CURRENT is None:
            button(layout,"Open Facial Anatomy Review","enter")
            return
        s=ctx.scene.ues26
        button(layout,"Exit Facial Anatomy Review","leave")
        layout.label(text=CURRENT.status)
        row=layout.row(align=True)
        for view in VIEWS:
            button(row,view.title(),view)
        button(layout,"Show hair" if CURRENT.hair_hidden else "Hide hair for brow inspection","hair")
        box=layout.box()
        box.prop(s,"case",text="")
        button(box,"Run Guided Sweep","review")
        box.prop(s,"speed",slider=True)
        box.prop(s,"loop")
        row=box.row(align=True)
        button(row,"Resume" if CURRENT.paused else "Pause","pause")
        button(row,"Cancel","cancel")
        button(row,"Neutral","reset")
        box.prop(s,"verdict")
        box.prop(s,"note")
        button(box,"Save Owner Verdict","record")
        if CURRENT.saved:
            box.label(text=CURRENT.saved,icon="CHECKMARK")
        button(layout,"Corrective on · compare off" if CURRENT.surface.corrective else "Corrective off · compare on","compare")
        layout.label(text=f"Peak local travel {CURRENT.surface.applied_max_mm:.1f} mm")
        layout.prop(s,"side")
        for field in LABELS:
            layout.prop(s,field,slider=True)
        button(layout,"Apply Facial Controls","apply")
        mix=layout.box()
        for key in ("gaze","lid","head_turn","neck_tilt"):
            mix.prop(s,key,slider=True)
        button(mix,"Apply Coordinated Targets","combined")


def main():
    def guard(original):
        def poll(cls,ctx):
            return CURRENT is None and original(ctx)
        return classmethod(poll)
    for module in (prior,HEAD,HEAD.prior,HEAD.prior.earlier,ARM):
        for cls in (module.Command,module.Panel):
            cls.poll=guard(cls.poll)
    prior.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues26=PointerProperty(type=Settings)
    sys.modules["ues26_live"]=SimpleNamespace(current=lambda:CURRENT,report=REPORT,
                  session_file=HEAD.SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
