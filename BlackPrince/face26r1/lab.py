"""Range and surface inspection in the existing full-character Movement Lab."""
from dataclasses import asdict
from datetime import datetime,timezone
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
from BlackPrince.face26 import lab as prior
from BlackPrince.face26.profile import FaceMove,FaceSide,LABELS,SIDES
from BlackPrince.face26r1.publication import PUBLISHED
from BlackPrince.face26r1.ranges import CASES,MAXIMA_MM,guide
from BlackPrince.face26r1.surface import CalibratedSurface
from BlackPrince.ues.publication import atomic_json,read,sha

OWNER=prior.OWNER
REPORT=Path(os.environ["BLACKPRINCE_UES26R1_OWNER"])/f"ues26r1-{uuid4().hex}.json"
CURRENT=None


class Settings(bpy.types.PropertyGroup):
    side:EnumProperty(name="Apply to",items=[(s,s.title(),"") for s in ("both",*SIDES)])
    case:EnumProperty(name="Group",items=CASES)
    channel:EnumProperty(name="Control",items=[(k,v,"") for k,v in LABELS.items()])
    intensity:FloatProperty(name="Peak intensity",min=0.,max=1.,default=1.,subtype="FACTOR")
    speed:FloatProperty(name="Movement speed",min=.15,max=.50,default=.43,precision=2)
    hold:FloatProperty(name="Intermediate peak hold (s)",min=.2,max=2.,default=.75,precision=2)
    verdict:EnumProperty(name="Verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])
    note:StringProperty(name="Observation",maxlen=512)


class Review(prior.Review):
    def __init__(self,ctx):
        self.upper_body=False
        # Reuse the verified controls' viewport/pose adapter and sole facial motor.
        super().__init__(ctx)
        self.skin_only=False
        self.shading_mode="solid"
        self.form=None
        self.next_at=0.
        self.requested={}
        self.channel_trace=None
        try:
            self.surface.close()
            self.surface=CalibratedSurface(self.skin)
            self.apply(ctx)
        except BaseException:
            self.close()
            raise

    def focus(self,ctx):
        super().focus(ctx)
        if self.upper_body:
            for area in ctx.screen.areas if ctx.screen else ():
                if area.type=="VIEW_3D":
                    camera=area.spaces.active.region_3d
                    camera.view_location=Vector((0.,-.038,1.386))
                    camera.view_distance=.74

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.012)

    def start(self,ctx,mode):
        s=ctx.scene.ues26r1
        requested=guide(s.case,s.speed,s.intensity,s.side,None if mode=="group" else s.channel)
        self.motor.reset(OWNER)
        self.surface.preview(False)
        self.apply(ctx)
        self.proof=None
        self.trace.clear()
        self.next_at=0.
        self.paused=False
        self.form=mode
        self.case=s.case if mode=="group" else s.channel
        self.queue=requested
        self.requested={}
        self.wake()

    def submit_target(self,move,eyes=None,head=None):
        self.surface.preview(False)
        self.submit(move,eyes,head)
        self.requested={s:asdict(getattr(move,s)) for s in SIDES if getattr(move,s) is not None}

    def advance(self,ctx):
        now=monotonic()
        dt,self.clock=min(.05,max(0.,now-self.clock)),now
        if self.paused:
            return .08
        if not self.motor.active and self.queue:
            wait=self.next_at-now
            if wait>0.:
                return min(.08,wait)
            face,eyes,head,self.channel_trace=self.queue.pop(0)
            self.submit_target(face,eyes,head)
            if self.form=="group":
                ctx.scene.ues26r1.channel=max(LABELS,key=lambda name:
                    max((v[name] for v in self.requested.values()),default=0.))
        if self.motor.active:
            result=self.motor.tick(dt)
            self.apply(ctx)
            self.status=f"{result.status.title()} {result.progress:.0%}"
            if self.case and result.status=="reached":
                self.trace[-1].update(motor=result.to_wire(),activation=self.feedback,
                    local_mm_by_side=self.surface.per_side_mm.copy(),intermediate_peak=self.channel_trace)
                if self.channel_trace and self.queue:
                    self.next_at=now+ctx.scene.ues26r1.hold
                    self.status="Holding this control's peak"
            elif result.status in ("cancelled","failed"):
                self.case=None
                self.queue.clear()
            elif result.status=="reached":
                self.status="Target held"
            return 1/30
        if self.case:
            self.proof={"case":self.case,"mode":self.form,"segments":list(self.trace),
                        "revision":self.motor.state.revision}
            self.case=None
            self.status="Guide complete · peak held"
        return None

    def record(self,s):
        proof=self.proof
        if proof:
            selected=s.case if proof["mode"]=="group" else s.channel
            if proof["case"]!=selected or proof["revision"]!=self.motor.state.revision or self.motor.active:
                proof=None
        if proof is None and s.verdict!="NOT TESTED":
            raise ValueError("Complete this group or control sweep before assigning a verdict")
        data=read(REPORT) if REPORT.exists() else {"schema":"mk37.ues2.facial_range_owner/1",
                "publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":proof["case"] if proof else s.case,
             "verdict":s.verdict,"note":s.note,"recorded_utc":datetime.now(timezone.utc).isoformat(),
             "view":self.view,"upper_body_view":self.upper_body,"skin_only":self.skin_only,
             "shading":self.shading_mode,"corrective_enabled":self.surface.corrective,
             "neutral_comparison":self.surface.neutral_preview,"trace":proof})
        atomic_json(REPORT,data)
        self.saved=f"Saved {s.verdict} · {len(data['observations'])} verdict(s)"


def tick():
    if CURRENT is None:
        return None
    try:
        delay=CURRENT.advance(bpy.context)
    except (ValueError,RuntimeError,PermissionError) as exc:
        CURRENT.status=str(exc)
        CURRENT.queue.clear()
        CURRENT.case=None
        delay=None
    prior.HEAD.SHOULDER.redraw()
    return delay


class Command(bpy.types.Operator):
    bl_idname="ues26r1.lab"
    bl_label="Facial Range Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return prior.Command.poll(ctx) if CURRENT is None else prior.HEAD.SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        a=self.action
        s=ctx.scene.ues26r1
        try:
            if a=="enter":
                if CURRENT or prior.CURRENT or prior.ARM.SESSION:
                    raise ValueError("Exit the active anatomy review first")
                prior.ARM.enter(ctx)
                try:
                    CURRENT=Review(ctx)
                except Exception:
                    prior.ARM.leave(ctx)
                    raise
            elif CURRENT is None:
                return {"CANCELLED"}
            elif a=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.close()
                CURRENT=None
                prior.ARM.leave(ctx)
            elif a in prior.VIEWS or a=="torso":
                if a=="torso":
                    CURRENT.upper_body=not CURRENT.upper_body
                else:
                    CURRENT.view=a
                CURRENT.focus(ctx)
            elif a in ("solid","material"):
                CURRENT.shading_mode=a
                for shade,_,_ in CURRENT.shading:
                    shade.type="MATERIAL" if a=="material" else "SOLID"
                    shade.color_type="TEXTURE"
            elif a=="skin":
                CURRENT.skin_only=not CURRENT.skin_only
                prior.HEAD.SHOULDER.display(ctx,CURRENT.skin_only)
                if not CURRENT.skin_only and CURRENT.hair_hidden:
                    CURRENT.hair.hide_set(True,view_layer=CURRENT.view_layer)
            elif a=="hair":
                if CURRENT.skin_only:
                    raise ValueError("Restore dressed view to toggle hair individually")
                CURRENT.hair_hidden=not CURRENT.hair_hidden
                CURRENT.hair.hide_set(CURRENT.hair_hidden or CURRENT.hair_was_hidden,view_layer=CURRENT.view_layer)
            elif a=="compare":
                CURRENT.surface.corrective=not CURRENT.surface.corrective
                CURRENT.apply(ctx)
            elif a=="neutral_preview":
                if CURRENT.motor.active or CURRENT.queue:
                    raise ValueError("Compare the neutral face after the pose settles")
                CURRENT.surface.preview(not CURRENT.surface.neutral_preview)
                CURRENT.apply(ctx)
            elif a=="record":
                CURRENT.record(s)
                self.report({"INFO"},CURRENT.saved)
            elif a=="pause":
                CURRENT.paused=not CURRENT.paused
                CURRENT.status="Paused" if CURRENT.paused else "Resuming"
                CURRENT.wake()
            elif a=="cancel":
                CURRENT.queue.clear()
                CURRENT.case=CURRENT.proof=None
                CURRENT.paused=False
                CURRENT.motor.cancel(OWNER)
                CURRENT.wake()
            elif CURRENT.motor.active or CURRENT.queue:
                raise ValueError("Wait for the active sweep or cancel")
            elif a in ("group","channel"):
                CURRENT.start(ctx,a)
            elif a=="apply":
                values=CURRENT.feedback["requested"]
                goals=tuple(FaceSide(**{**values[side],s.channel:s.intensity})
                            if s.side in ("both",side) else None for side in SIDES)
                CURRENT.submit_target(FaceMove(*goals,speed=s.speed))
                CURRENT.proof=None
                CURRENT.paused=False
            elif a=="reset":
                CURRENT.motor.reset(OWNER)
                CURRENT.surface.preview(False)
                CURRENT.apply(ctx)
                CURRENT.proof=None
                CURRENT.requested={}
                CURRENT.status="Neutral face"
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError,OSError) as exc:
            if CURRENT is not None:
                CURRENT.status=str(exc)
            self.report({"WARNING"},str(exc))
            return {"CANCELLED"}
        finally:
            prior.HEAD.SHOULDER.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES26R1_PT_range"
    bl_label="UES-2.6-R1 Facial Range Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"
    bl_order=-28

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def btn(box,label,action):
            box.operator(Command.bl_idname,text=label).action=action
        layout=self.layout
        if not CURRENT:
            btn(layout,"Open Facial Range Review","enter")
            return
        s=ctx.scene.ues26r1
        btn(layout,"Exit Facial Range Review","leave")
        layout.label(text=CURRENT.status)
        row=layout.row(align=True)
        for view in prior.VIEWS:
            btn(row,view.title(),view)
        row=layout.row(align=True)
        btn(row,"Face close-up" if CURRENT.upper_body else "Neck and shoulders","torso")
        btn(row,"Dressed" if CURRENT.skin_only else "Skin only","skin")
        row=layout.row(align=True)
        btn(row,"Solid texture","solid")
        btn(row,"Material preview","material")
        btn(layout,"Show hair" if CURRENT.hair_hidden else "Hide hair","hair")
        box=layout.box()
        box.prop(s,"side")
        box.prop(s,"intensity",slider=True)
        box.prop(s,"speed",slider=True)
        box.prop(s,"hold")
        box.prop(s,"case",text="")
        btn(box,"Run Group Sweep","group")
        box.prop(s,"channel",text="")
        row=box.row(align=True)
        btn(row,"Run Control Sweep","channel")
        btn(row,"Apply Level","apply")
        row=box.row(align=True)
        btn(row,"Resume" if CURRENT.paused else "Pause","pause")
        btn(row,"Cancel","cancel")
        btn(row,"Reset","reset")
        btn(layout,"Show held face" if CURRENT.surface.neutral_preview else "Compare neutral face","neutral_preview")
        btn(layout,"Corrective on · compare off" if CURRENT.surface.corrective else "Corrective off · compare on","compare")
        measures=layout.box()
        measures.label(text=f"{LABELS[s.channel]} · isolated target {MAXIMA_MM[s.channel]:.2f} mm")
        for side in SIDES:
            requested=CURRENT.requested.get(side,{}).get(s.channel)
            text="—" if requested is None else f"{requested:.0%}"
            raw=CURRENT.feedback["requested"][side][s.channel]
            resolved=CURRENT.feedback["effective"][side][s.channel]
            travel=CURRENT.surface.per_side_mm[side]
            measures.label(text=f"{side.title()} · target {text} · motor {raw:.0%} · mixed {resolved:.0%}")
            measures.label(text=f"{side.title()} local surface peak {travel:.1f} mm")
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
    eye=prior.prior
    head=prior.HEAD
    for module in (prior,eye,head,head.prior,head.prior.earlier,prior.ARM):
        for cls in (module.Command,module.Panel):
            cls.poll=guard(cls.poll)
    prior.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues26r1=PointerProperty(type=Settings)
    sys.modules["ues26r1_live"]=SimpleNamespace(current=lambda:CURRENT,report=REPORT,
                           session_file=prior.HEAD.SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
