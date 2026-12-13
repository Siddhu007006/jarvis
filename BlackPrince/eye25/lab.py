"""Ocular review in the existing Black Prince Movement Lab."""
from datetime import datetime, timezone
from math import cos, pi, sin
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

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import ANGLES, EyeGoal, OcularMove, engine
from BlackPrince.eye25.publication import PUBLISHED
from BlackPrince.eye25.surface import OcularSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24 import lab as prior
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.ues.publication import atomic_json, read, sha

REPORT = Path(os.environ["BLACKPRINCE_UES25_OWNER"])/f"ues25-{uuid4().hex}.json"
OWNER = "ues25"
CASES = (
    ("left","Left eye independent","Watch the right eye remain steady"),
    ("right","Right eye independent","Watch the left eye remain steady"),
    ("gaze","Coordinated gaze","Review horizontal, vertical and diagonal movement"),
    ("distance","Near and far convergence","Watch the angle change with target depth"),
    ("lids","Partial and full closure","Inspect where the two lid edges meet"),
    ("one_lid","Left and right closure","Watch the opposite eye remain open"),
    ("lids_gaze","Eyes and lids together","Compare down gaze and reopening"),
    ("pursuit","Moving target tracking","Follow three connected target positions"),
    ("head","Head and neck tracking","Fix a point while the head changes, then move the point with the neck"),
)
VIEWS = {"front":(0.,-1.,0.),"quarter":(.48,-1.,.04),"side":(1.,-.34,.0)}
ZERO = EyeGoal()
CURRENT = None


def angle(name, value):
    return FloatProperty(name=name,min=-value,max=value,precision=1)


class Settings(bpy.types.PropertyGroup):
    left_turn:angle("Left turn",ANGLES[0])
    left_lift:angle("Left lift",ANGLES[1])
    right_turn:angle("Right turn",ANGLES[0])
    right_lift:angle("Right lift",ANGLES[1])
    left_lid:FloatProperty(name="Left lid closure",min=0.,max=1.,subtype="FACTOR")
    right_lid:FloatProperty(name="Right lid closure",min=0.,max=1.,subtype="FACTOR")
    aim_turn:angle("Target left / right",19.)
    aim_lift:angle("Target up / down",11.)
    depth:FloatProperty(name="Target distance (m)",min=.24,max=2.,default=.7,precision=2)
    head_turn:angle("Head turn",12.)
    neck_turn:angle("Neck turn",6.)
    speed:FloatProperty(name="Movement speed",min=.15,max=.50,default=.40,precision=2)
    marker:BoolProperty(name="Show target marker",default=True)
    loop:BoolProperty(name="Loop guide")
    note:StringProperty(name="Observation",maxlen=512)
    case:EnumProperty(name="Guided case",items=CASES)
    verdict:EnumProperty(name="Verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])


def guide(model,case,speed):
    def eyes(left=ZERO,right=ZERO):
        return OcularMove(left,right,fixation=False,speed=speed),None

    def aim(y,p,d,head=None):
        return OcularMove(point_m=model.point(y,p,d),fixation=True,speed=speed),head

    if case=="left":
        return [eyes(EyeGoal(9.,3.)),eyes(EyeGoal(-9.,-3.))]
    if case=="right":
        return [eyes(right=EyeGoal(-9.,3.)),eyes(right=EyeGoal(9.,-3.))]
    if case=="gaze":
        return [eyes(EyeGoal(y,p),EyeGoal(y,p)) for y,p in ((9.,2.),(-9.,0.),(0.,8.),(-5.,-6.))]
    if case=="distance":
        return [aim(0.,0.,.25),aim(0.,0.,1.85)]
    if case=="lids":
        return [eyes(EyeGoal(closure=x),EyeGoal(closure=x)) for x in (.48,1.,0.)]
    if case=="one_lid":
        return [eyes(EyeGoal(closure=1.)),eyes(right=EyeGoal(closure=1.)),eyes()]
    if case=="lids_gaze":
        return [eyes(EyeGoal(3.,-7.,.15),EyeGoal(3.,-7.,.15)),
                eyes(EyeGoal(3.,-7.,.85),EyeGoal(3.,-7.,.85)),eyes()]
    if case=="pursuit":
        return [aim(-7.,-3.,.77),aim(0.,5.,.77),aim(7.,1.,.77)]
    if case=="head":
        return [aim(1.,1.,1.15),
                (OcularMove(speed=speed),CervicalMove((1.,-2.,0.),(1.,-4.,0.),speed=speed)),
                aim(8.,2.,1.15,CervicalMove((1.,3.,0.),(1.,5.,0.),speed=speed))]
    raise ValueError("Unknown ocular case")


class Review:
    def __init__(self,ctx):
        self.motor = engine(prior.SHOULDER.MODEL)
        self.model = self.motor.kinematics.anatomy
        self.skin = bpy.data.objects["body"]
        self.surface = OcularSurface(self.skin)
        self.rig = prior.SHOULDER.rig()
        self.proof = self.case = None
        self.trace,self.queue = [],[]
        self.paused = False
        self.clock = monotonic()
        self.draws = self.updates = 0
        self.view = "front"
        self.feedback = None
        self.status = "Neutral gaze"
        self.saved = ""
        self.hook = None
        self.shades = []
        try:
            for area in ctx.screen.areas if ctx.screen else ():
                if area.type=="VIEW_3D":
                    shade=area.spaces.active.shading
                    self.shades.append((shade,shade.type,shade.color_type))
                    shade.type="SOLID"
                    shade.color_type="TEXTURE"
            for m in self.skin.data.materials:
                if m and m.node_tree:
                    image=next((n for n in m.node_tree.nodes if n.type=="TEX_IMAGE" and n.image),None)
                    if image:
                        m.node_tree.nodes.active=image
            self.apply(ctx)
            self.focus(ctx)
            self.hook = bpy.types.SpaceView3D.draw_handler_add(self.draw_marker,(),"WINDOW","POST_VIEW")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.hook is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.hook,"WINDOW")
        for shade,t,color in self.shades:
            shade.type=t
            shade.color_type=color
        self.surface.close()

    def draw_marker(self):
        s = getattr(bpy.context.scene,"ues25",None)
        point = self.feedback["point_m"]
        if not s or not s.marker or point is None:
            return
        center = Vector(self.model.eye_center)
        delta = Vector(point)-center
        # Draw the direction near the face so far points remain visible in close-up.
        p = center+.15*delta.normalized()
        # Raise the ring above the iris line to keep the lids unobstructed.
        p.z += .055
        mag = .007
        vs = [(p.x+mag*cos(i*2*pi/32),p.y,p.z+mag*sin(i*2*pi/32)) for i in range(33)]
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        batch = batch_for_shader(shader,"LINE_STRIP",{"pos":vs})
        shader.bind()
        shader.uniform_float("color",(.20,1.,.79,1.))
        batch.draw(shader)
        self.draws += 1

    def focus(self,ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type=="VIEW_3D":
                camera = area.spaces.active.region_3d
                camera.view_location = Vector((0.,-.063,1.565))
                camera.view_rotation = Vector(VIEWS[self.view]).to_track_quat("Z","Y")
                camera.view_distance = .285
                camera.view_perspective = "ORTHO"

    def apply(self,ctx):
        mirror(self.rig,self.motor)
        self.surface.update(self.motor)
        ctx.view_layer.update()
        self.feedback=self.model.feedback(self.motor.state)
        self.updates+=1

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.012)

    def submit(self,request,head=None):
        extras=() if head is None else head.compile().objectives
        result=self.motor.submit(OWNER,request.compile(self.model,extras))
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)
        self.status="Moving"
        if self.case:
            self.trace.append({"objective":request.to_wire(),
                               "cervical":None if head is None else head.to_wire()})
        self.wake()

    def advance(self,ctx):
        now=monotonic()
        dt,self.clock=min(.05,now-self.clock),now
        if self.paused:
            return .08
        if not self.motor.active and self.queue:
            self.submit(*self.queue.pop(0))
        if self.motor.active:
            what=self.motor.tick(dt)
            self.apply(ctx)
            self.status=f"{what.status.title()} {what.progress:.0%}"
            if what.status=="reached" and self.case:
                self.trace[-1].update(motor=what.to_wire(),ocular=self.feedback)
            elif what.status in ("failed","cancelled"):
                self.case=None
                self.queue.clear()
            return 1/30
        if self.case:
            self.proof={"case":self.case,"segments":list(self.trace),"revision":self.motor.state.revision}
            self.case=None
            self.status="Guide complete"
            if ctx.scene.ues25.loop:
                self.start(ctx)
                return .75
        return None

    def start(self,ctx):
        s=ctx.scene.ues25
        self.motor.reset(OWNER)
        self.apply(ctx)
        self.trace.clear()
        self.proof=None
        self.case=s.case
        self.queue=guide(self.model,s.case,s.speed)
        self.wake()

    def record(self,s):
        proof=self.proof
        if proof is not None and (proof["case"]!=s.case or self.motor.active
                                  or proof["revision"]!=self.motor.state.revision):
            proof=None
        if proof is None and s.verdict!="NOT TESTED":
            raise ValueError("Finish the selected guide before assigning PASS or FAIL")
        data=read(REPORT) if REPORT.exists() else {
            "schema":"mk37.ues2.ocular_owner/1","publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":s.case,"verdict":s.verdict,"note":s.note,"view":self.view,
            "trace":proof,"recorded_utc":datetime.now(timezone.utc).isoformat()})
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
    prior.SHOULDER.redraw()
    return result


class Command(bpy.types.Operator):
    bl_idname="ues25.lab"
    bl_label="Eye and Eyelid Anatomy Lab"
    action:StringProperty()

    @classmethod
    def poll(cls,ctx):
        return prior.SHOULDER.EARLIER["session"]()

    def execute(self,ctx):
        global CURRENT
        s=ctx.scene.ues25
        a=self.action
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
            elif not CURRENT:
                return {"CANCELLED"}
            elif a=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.close()
                CURRENT=None
                prior.ARM.leave(ctx)
            elif a in VIEWS:
                CURRENT.view=a
                CURRENT.focus(ctx)
            elif a=="record":
                CURRENT.record(s)
                self.report({"INFO"},CURRENT.saved)
            elif a=="pause":
                CURRENT.paused=not CURRENT.paused
                CURRENT.status="Paused" if CURRENT.paused else "Resuming"
                CURRENT.wake()
            elif a=="cancel":
                CURRENT.case=CURRENT.proof=None
                CURRENT.queue.clear()
                CURRENT.paused=False
                CURRENT.motor.cancel(OWNER)
                CURRENT.wake()
            elif a in ("apply","aim","head"):
                if a=="apply":
                    left=EyeGoal(s.left_turn,s.left_lift,s.left_lid)
                    right=EyeGoal(s.right_turn,s.right_lift,s.right_lid)
                    CURRENT.submit(OcularMove(left,right,fixation=False,speed=s.speed))
                elif a=="aim":
                    point=CURRENT.model.point(s.aim_turn,s.aim_lift,s.depth)
                    CURRENT.submit(OcularMove(point_m=point,fixation=True,speed=s.speed))
                else:
                    CURRENT.submit(OcularMove(speed=s.speed),CervicalMove(
                        (0.,s.neck_turn,0.),(0.,s.head_turn,0.),speed=s.speed))
                CURRENT.proof=CURRENT.case=None
                CURRENT.queue.clear()
                CURRENT.paused=False
            elif CURRENT.motor.active or CURRENT.queue:
                raise ValueError("Wait for the current segment or cancel")
            elif a=="review":
                CURRENT.paused=False
                CURRENT.start(ctx)
            elif a=="reset":
                CURRENT.motor.reset(OWNER)
                CURRENT.apply(ctx)
                CURRENT.proof=None
                CURRENT.status="Neutral gaze"
                for k in ("left_turn","left_lift","right_turn","right_lift","left_lid","right_lid",
                          "head_turn","neck_turn","aim_turn","aim_lift"):
                    setattr(s,k,0.)
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,PermissionError,OSError) as exc:
            if CURRENT:
                CURRENT.status=str(exc)
            self.report({"WARNING"},str(exc))
            prior.SHOULDER.redraw()
            return {"CANCELLED"}
        prior.SHOULDER.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES25_PT_ocular"
    bl_label="UES-2.5 Eye and Eyelid Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"
    bl_order=-26

    @classmethod
    def poll(cls,ctx):
        return Command.poll(ctx)

    def draw(self,ctx):
        def button(box,title,action):
            box.operator(Command.bl_idname,text=title).action=action
        layout=self.layout
        if not CURRENT:
            button(layout,"Open Eye and Eyelid Review","enter")
            return
        s=ctx.scene.ues25
        button(layout,"Exit Eye and Eyelid Review","leave")
        layout.label(text=CURRENT.status)
        row=layout.row(align=True)
        for view in VIEWS:
            button(row,view.title(),view)
        g=layout.box()
        g.prop(s,"case",text="")
        button(g,"Run Guided Review","review")
        g.prop(s,"speed",slider=True)
        g.prop(s,"loop")
        row=g.row(align=True)
        button(row,"Resume" if CURRENT.paused else "Pause","pause")
        button(row,"Cancel","cancel")
        button(row,"Neutral","reset")
        g.prop(s,"verdict")
        g.prop(s,"note")
        button(g,"Save Owner Verdict","record")
        if CURRENT.saved:
            g.label(text=CURRENT.saved,icon="CHECKMARK")
        box=layout.box()
        for side in ("left","right"):
            row=CURRENT.feedback["sides"][side]
            box.label(text=f"{side.title()} · {row['angles_deg'][0]:+.1f}° / {row['angles_deg'][1]:+.1f}° · lid {row['closure']:.0%}")
            for name in ("turn","lift","lid"):
                box.prop(s,f"{side}_{name}",slider=True)
        button(box,"Move Eyes and Lids","apply")
        box=layout.box()
        for name in ("aim_turn","aim_lift","depth","marker"):
            box.prop(s,name)
        button(box,"Track Target","aim")
        if CURRENT.feedback["point_m"] is not None:
            error=max(row["fixation_error_deg"] for row in CURRENT.feedback["sides"].values())
            box.label(text=f"Max fixation error {error:.2f}°")
        box.prop(s,"head_turn")
        box.prop(s,"neck_turn")
        button(box,"Move Head and Neck","head")


def main():
    def guard(original):
        def poll(cls,ctx):
            return CURRENT is None and original(ctx)
        return classmethod(poll)
    for k in (prior,prior.prior,prior.prior.earlier,prior.ARM):
        for cls in (k.Command,k.Panel):
            cls.poll=guard(cls.poll)
    prior.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues25=PointerProperty(type=Settings)
    sys.modules["ues25_live"]=SimpleNamespace(current=lambda:CURRENT,report=REPORT,
        session_file=prior.SHOULDER.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
