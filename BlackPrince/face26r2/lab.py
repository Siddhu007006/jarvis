"""Dedicated correction review in the existing disposable Movement Lab."""
from datetime import datetime,timezone
import os
from pathlib import Path
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import EnumProperty,PointerProperty,StringProperty

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.face26r1 import lab as prior
from BlackPrince.face26.profile import LABELS
from BlackPrince.face26r2.publication import PUBLISHED
from BlackPrince.face26r2.review_plan import CASES,plan
from BlackPrince.face26r2.surface import ReconstructedSurface
from BlackPrince.ues.publication import atomic_json,read,sha

REPORT=Path(os.environ["BLACKPRINCE_UES26R2_OWNER"])/f"ues26r2-{uuid4().hex}.json"
OWNER=prior.OWNER
FACE=prior.prior
CURRENT=None


class Settings(bpy.types.PropertyGroup):
    case:EnumProperty(name="Correction review",items=CASES)


class Review(prior.Review):
    def __init__(self,ctx):
        super().__init__(ctx)
        self.wire_state=(self.skin.show_wire,self.skin.show_all_edges)
        try:
            self.surface.close()
            self.surface=ReconstructedSurface(self.skin)
            self.apply(ctx)
        except BaseException:
            self.close()
            raise

    def close(self):
        if hasattr(self,"wire_state"):
            self.skin.show_wire,self.skin.show_all_edges=self.wire_state
        super().close()

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.012)

    def start(self,ctx,mode):
        s=ctx.scene.ues26r1
        case=ctx.scene.ues26r2.case
        queued=plan(case,s.speed,s.intensity,s.side,None if mode=="group" else s.channel)
        self.motor.reset(OWNER)
        self.surface.preview(False)
        self.surface.show_source_lid=True
        self.apply(ctx)
        self.proof=None
        self.trace.clear()
        self.next_at=0.
        self.paused=False
        self.form=mode
        self.case=case if mode=="group" else s.channel
        self.queue=queued
        self.requested={}
        self.wake()

    def record_stage(self,ctx):
        s=ctx.scene.ues26r1
        proof=self.proof
        if proof:
            selected=ctx.scene.ues26r2.case if proof["mode"]=="group" else s.channel
            if (proof["case"]!=selected or proof["revision"]!=self.motor.state.revision
                    or self.motor.active or any(x["motor"]["status"]!="reached" for x in proof["segments"])):
                proof=None
        if proof is None and s.verdict!="NOT TESTED":
            raise ValueError("Complete the selected movement before assigning a verdict")
        data=read(REPORT) if REPORT.exists() else {"schema":"mk37.ues2.facial_reconstruction_owner/1",
                "publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":proof["case"] if proof else ctx.scene.ues26r2.case,
             "verdict":s.verdict,"note":s.note,"recorded_utc":datetime.now(timezone.utc).isoformat(),
             "view":self.view,"wireframe":self.skin.show_wire,"hair_hidden":self.hair_hidden,
             "corrective_enabled":self.surface.corrective,"source_lid_preview":self.surface.show_source_lid,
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
    FACE.HEAD.SHOULDER.redraw()
    return delay


class Command(bpy.types.Operator):
    bl_idname="ues26r2.lab"
    bl_label="Facial Reconstruction Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return FACE.HEAD.SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        a=self.action
        try:
            if a=="enter":
                if CURRENT or prior.CURRENT or FACE.CURRENT or FACE.ARM.SESSION:
                    raise ValueError("Exit the active anatomy review first")
                FACE.ARM.enter(ctx)
                try:
                    CURRENT=Review(ctx)
                except Exception:
                    FACE.ARM.leave(ctx)
                    raise
            elif CURRENT is None:
                return {"CANCELLED"}
            elif a=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.close()
                CURRENT=None
                FACE.ARM.leave(ctx)
            elif a in FACE.VIEWS:
                CURRENT.view=a
                CURRENT.focus(ctx)
            elif a=="wire":
                CURRENT.skin.show_wire=not CURRENT.skin.show_wire
                CURRENT.skin.show_all_edges=CURRENT.skin.show_wire
            elif a=="hair":
                CURRENT.hair_hidden=not CURRENT.hair_hidden
                CURRENT.hair.hide_set(CURRENT.hair_hidden or CURRENT.hair_was_hidden,view_layer=CURRENT.view_layer)
            elif a=="record":
                CURRENT.record_stage(ctx)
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
                raise ValueError("Pause for inspection or wait for the strongest level")
            elif a in ("compare","source_lid","neutral_preview"):
                shape=CURRENT.surface
                if a=="compare":
                    shape.corrective=not shape.corrective
                elif a=="source_lid":
                    shape.show_source_lid=not shape.show_source_lid
                    shape._last=None
                else:
                    shape.preview(not shape.neutral_preview)
                CURRENT.apply(ctx)
            elif a in ("group","channel"):
                CURRENT.start(ctx,a)
            elif a=="reset":
                CURRENT.motor.reset(OWNER)
                CURRENT.surface.preview(False)
                CURRENT.surface.show_source_lid=True
                CURRENT.apply(ctx)
                CURRENT.proof=None
                CURRENT.requested={}
                CURRENT.status="Neutral face"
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
    bl_idname="UES26R2_PT_reconstruction"
    bl_label="UES-2.6-R2 Facial Reconstruction Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"
    bl_order=-29

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def btn(box,label,action):
            box.operator(Command.bl_idname,text=label).action=action
        layout=self.layout
        if CURRENT is None:
            btn(layout,"Open Facial Correction Review","enter")
            return
        s=ctx.scene.ues26r1
        btn(layout,"Exit Facial Correction Review","leave")
        layout.label(text=CURRENT.status)
        row=layout.row(align=True)
        for view in FACE.VIEWS:
            btn(row,view.title(),view)
        row=layout.row(align=True)
        btn(row,"Show hair" if CURRENT.hair_hidden else "Hide hair","hair")
        btn(row,"Hide wire" if CURRENT.skin.show_wire else "Show wire","wire")
        box=layout.box()
        box.prop(s,"side")
        box.prop(s,"intensity",slider=True)
        box.prop(s,"speed",slider=True)
        box.prop(s,"hold")
        box.prop(ctx.scene.ues26r2,"case",text="")
        btn(box,"Run Correction Guide","group")
        box.prop(s,"channel",text="")
        btn(box,"Isolate Selected Control","channel")
        row=box.row(align=True)
        btn(row,"Resume" if CURRENT.paused else "Pause","pause")
        btn(row,"Cancel","cancel")
        btn(row,"Reset","reset")
        btn(layout,"Show held face" if CURRENT.surface.neutral_preview else "Compare neutral face","neutral_preview")
        btn(layout,"Try experimental lid path" if CURRENT.surface.show_source_lid else "Restore inherited lid path","source_lid")
        btn(layout,"Disable facial limiter" if CURRENT.surface.corrective else "Enable facial limiter","compare")
        box=layout.box()
        box.label(text=LABELS[s.channel])
        for side in ("left","right"):
            f=CURRENT.feedback["requested"][side][s.channel]
            box.label(text=f"{side.title()} {f:.0%} · face travel {CURRENT.surface.per_side_mm[side]:.1f} mm")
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
    for module in (prior,FACE,FACE.prior,FACE.HEAD,FACE.HEAD.prior,FACE.HEAD.prior.earlier,FACE.ARM):
        for cls in (module.Command,module.Panel):
            cls.poll=guard(cls.poll)
    prior.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues26r2=PointerProperty(type=Settings)
    sys.modules["ues26r2_live"]=SimpleNamespace(current=lambda:CURRENT,report=REPORT,
             session_file=FACE.HEAD.SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
