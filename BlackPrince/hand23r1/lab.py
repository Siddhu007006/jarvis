"""R1 controls in the existing disposable Hand Anatomy Lab window."""
import os
from pathlib import Path
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
from mathutils import Quaternion,Vector
import numpy as np
from numpy.linalg import LinAlgError

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.hand23 import lab as earlier
from BlackPrince.hand23.profile import HandGoal,HandMove,curl
from BlackPrince.hand23.surface import mirror
from BlackPrince.hand23r1.arch import engine
from BlackPrince.hand23r1.grasp import ObjectGoal,feedback,supported_plan
from BlackPrince.hand23r1.mesh import MeshProbe
from BlackPrince.hand23r1.publication import PUBLISHED
from BlackPrince.hand23r1.surface import Corrective
from BlackPrince.arm22.profile import ArmMove
from BlackPrince.shoulder21.profile import SIDES
from BlackPrince.ues.anatomy import multiply,rotate
from BlackPrince.ues.publication import atomic_json,read,sha
from BlackPrince.ues2.blender_surface import coordinates

OWNER="ues23r1"
REPORT=Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues23r1-{uuid4().hex}.json"
CASES=(
    ("arch","Cup and flatten","Compare the continuous arch with straight fingers and with flexion"),
    ("cylinder","Cylinder wrap","Approach and form around a fixed cylinder"),
    ("sphere","Sphere wrap","Adapt the finger lanes to a curved surface"),
    ("box","Box wrap","Fit the same solver to a plane-faced shape"),
    ("size","Change dimensions","Compare two object sizes using the selected shape"),
    ("both","Independent hands","Generate each hand's approach and closure in sequence"),
)
VIEWS=(("palm","Palm"),("dorsal","Dorsal"),("radial","Thumb side"),("quarter","¾"))
CURRENT=None


class Settings(bpy.types.PropertyGroup):
    side:EnumProperty(name="Hand",items=[(x,x.title(),"") for x in (*SIDES,"both")],default="left")
    shape:EnumProperty(name="Object",items=[(x,x.title(),"") for x in ("cylinder","sphere","box")])
    case:EnumProperty(name="Guided review",items=CASES)
    radius:FloatProperty(name="Radius or half width (mm)",min=12.,max=43.,default=23.,precision=1)
    length:FloatProperty(name="Half length (mm)",min=18.,max=68.,default=48.,precision=1)
    angle:FloatProperty(name="Object angle (°)",min=-45.,max=45.,default=0.,precision=1)
    reach:FloatProperty(name="Object offset (mm)",min=-25.,max=55.,default=0.,precision=1)
    cup:FloatProperty(name="Transverse cup (°)",min=0.,max=24.,default=20.,precision=1)
    arch:FloatProperty(name="Longitudinal arch (°)",min=-8.,max=17.,default=10.,precision=1)
    curl:FloatProperty(name="Finger curl",min=0.,max=1.,default=0.,precision=2)
    speed:FloatProperty(name="Movement speed",min=.15,max=.50,default=.44,precision=2)
    loop:BoolProperty(name="Loop guide")
    note:StringProperty(name="Observation",maxlen=512)
    verdict:EnumProperty(name="Verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])


def rig():
    return earlier.earlier.previous.rig()


class Review:
    # Reuse the published Blender draw and fixture lifetime adapter.
    draw_fixtures=earlier.Review.draw_fixtures
    close=earlier.Review.close
    remove_objects=earlier.Review.remove_objects

    def __init__(self,context):
        self.motor=engine(earlier.earlier.previous.MODEL)
        self.model=self.motor.kinematics.anatomy
        self.skin=bpy.data.objects["body"]
        self.surface=Corrective(self.skin,rig(),self.model)
        self.under=earlier.earlier.SESSION
        self.bind=coordinates(self.skin)
        self.objects={}
        self.fixture={}
        self.fixture_draws=0
        self.draw_handle=None
        self.clock=monotonic()
        self.upstream=None
        self.last=-1
        self.queue=[]
        self.trace=[]
        self.complete=None
        self.saved=None
        self.case=None
        self.status="Bind pose"
        self.view="quarter"
        self.paused=False
        self.plan={}
        self.path_min={}
        self.full_path_min={}
        self.segment=""
        try:
            self.probes={s:MeshProbe(self.skin,h,self.bind) for s,h in self.model.hands.items()}
            self.apply(context)
            self.focus(context)
            self.draw_handle=bpy.types.SpaceView3D.draw_handler_add(
                self.draw_fixtures,(),"WINDOW","POST_VIEW")
        except Exception:
            self.surface.close()
            raise

    def selected(self,args):
        return SIDES if args.side=="both" else (args.side,)

    def apply(self,ctx):
        motor=self.motor
        mirror(rig(),motor)
        pose=motor.state.pose.transforms
        upstream=tuple(pose[k] for k in sorted(self.model.shoulders.preview))
        self.surface.shape.value=0.
        if self.upstream!=upstream:
            earlier.earlier.previous.CORRECTIVE.update(ctx,neutral=upstream==tuple(
                self.model.bind[k] for k in sorted(self.model.shoulders.preview)))
            self.upstream=upstream
        self.under.shape.update(ctx,self.model.goals(motor.state))
        self.surface.update(ctx,motor)
        self.last=motor.state.revision

    def focus(self,ctx):
        args=ctx.scene.ues23r1
        sides=tuple(self.fixture) if self.fixture else self.selected(args)
        pose=self.motor.state.pose.transforms
        f=self.model.hands[sides[0]]
        w=pose[f.wrist]
        points=[]
        for side in sides:
            h=self.model.hands[side]
            points.append(Vector(pose[h.wrist].point(tuple(.070*x for x in h.axis))))
        center=sum(points,Vector())/len(points)
        if len(points)==1 and sides[0] in self.fixture:
            prop=self.fixture[sides[0]]
            center=center.lerp(Vector(prop.anchor.point(prop.shape.center)),.18)
        directions={"palm":f.palmar,"dorsal":tuple(-x for x in f.palmar),"radial":f.radial,
                    "quarter":tuple(a*.67+b*.77-c*.26 for a,b,c in zip(f.radial,f.palmar,f.axis))}
        direction=Vector(rotate(w.orientation_xyzw,directions[self.view]))
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type=="VIEW_3D":
                v=area.spaces.active.region_3d
                v.view_location=center
                v.view_rotation=direction.to_track_quat("Z","Y")
                v.view_perspective="ORTHO"
                v.view_distance=.59 if len(points)==1 else max(.75,(points[0]-points[1]).length*1.44)

    def mark(self,fixtures):
        if self.fixture==fixtures:
            return
        self.remove_objects()
        self.fixture=fixtures.copy()
        for side,spec in fixtures.items():
            obj=earlier.make_object(side,spec.shape)
            obj.location=spec.anchor.point(spec.shape.center)
            q=multiply(spec.anchor.orientation_xyzw,spec.shape.orientation)
            obj.rotation_mode="QUATERNION"
            obj.rotation_quaternion=Quaternion((q[3],*q[:3]))
            self.objects[side]=obj

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.013)

    def object_sequence(self,args,kind,radius,sides):
        fixtures={}
        stages={"approach":({},{}),"seat":({},{}),"closure":({},{})}
        plans={}
        speed=round(args.speed,2)
        spec=ObjectGoal(kind,radius,args.length/1000.,args.angle,args.reach/1000.)
        for s in sides:
            p=supported_plan(self.model,s,spec,skin_fit=self.probes[s].skin_fit)
            plans[s]=p
            fixtures[s]=p.fixture
            stages["approach"][0][s]=p.approach_hand
            stages["approach"][1].update({s:getattr(p.approach,s),
                  f"{s}_shoulder":getattr(p.approach,f"{s}_shoulder")})
            if p.closure is not None:
                stages["seat"][0][s]=p.seat_hand
                stages["seat"][1].update({s:getattr(p.closure,s),
                       f"{s}_shoulder":getattr(p.closure,f"{s}_shoulder")})
                stages["closure"][0][s]=p.hand
        requests=[]
        for label,(hands,arms) in stages.items():
            if hands:
                requests.append((label,HandMove(**hands,arm=ArmMove(**arms) if arms else None,
                                                 speed=speed),fixtures,plans))
        return requests

    def start(self,ctx,manual=False):
        s=ctx.scene.ues23r1
        sides=self.selected(s)
        speed=round(s.speed,2)
        self.case=None if manual else s.case
        self.trace=[]
        self.complete=None
        self.paused=False
        radius=s.radius/1000.
        if manual or s.case in ("cylinder","sphere","box"):
            self.queue=self.object_sequence(s,s.shape if manual else s.case,radius,sides)
        elif s.case=="arch":
            from BlackPrince.arm22.profile import ElbowGoal
            from BlackPrince.shoulder21.profile import ShoulderGoal
            support={}
            for side in sides:
                support[side]=ElbowGoal(44.,24.)
                support[f"{side}_shoulder"]=ShoulderGoal(59.,52.,4.)
            self.queue=[
                ("arch",HandMove(**{side:pose for side in sides},
                       arm=ArmMove(**support),speed=speed),{},{}) for pose in (
                    HandGoal(),HandGoal(palm=(12.,6.)),HandGoal(palm=(23.,15.)),
                    HandGoal(palm=(18.,10.),fingers=curl(.32)),HandGoal())]
        elif s.case=="size":
            self.queue=self.object_sequence(s,s.shape,max(.012,radius*.74),sides)
            self.queue+=self.object_sequence(s,s.shape,min(.043,radius*1.25),sides)
        else:
            self.queue=self.object_sequence(s,s.shape,radius,("left",))
            self.queue+=self.object_sequence(s,s.shape,radius,("right",))
        self.remove_objects()
        self.wake()

    def begin(self,ctx):
        self.segment,move,fixtures,self.plan=self.queue.pop(0)
        self.mark(fixtures)
        self.path_min={s:0. for s in fixtures}
        if self.segment=="approach":
            self.full_path_min=self.path_min.copy()
        result=self.motor.submit(OWNER,move.compile(self.motor))
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)

    def evidence(self):
        if not self.fixture:
            return {}
        coords=coordinates(self.skin)
        output={}
        for side,fix in self.fixture.items():
            h=self.model.hands[side]
            w=self.motor.state.pose.transforms[h.wrist]
            plan=self.plan[side]
            if self.segment!="closure":
                output[side]={"fixture":fix.wire(),"placement":plan.placement,
                    "path_min_vertex_sdf_m":self.path_min[side],"disposition":self.segment.upper()+"_ENDPOINT"}
                continue
            if plan.closure is None:
                output[side]={"fixture":fix.wire(),"placement":plan.placement,
                    "path_min_vertex_sdf_m":self.full_path_min[side],"disposition":"UNREACHABLE"}
                continue
            obj=fix.at(w)
            proxy=feedback(h,self.model.hand_goals(self.motor.state)[side],obj)
            native=self.probes[side].contact(coords,fix.anchor,fix.shape)
            verdict=native["status"]
            if self.full_path_min[side]<-.001:
                verdict="PATH_INTERFERENCE"
            if plan.placement["status"]!="REACHED":
                verdict="UNREACHABLE"
            output[side]={"fixture":fix.wire(),"placement":plan.placement,"proxy":proxy,"fit":plan.proxy,
                "mesh":native,"path_min_vertex_sdf_m":self.full_path_min[side],"disposition":verdict}
        return output

    def advance(self,ctx):
        now=monotonic()
        dt,self.clock=min(.05,max(0.,now-self.clock)),now
        if self.paused:
            return .15
        if self.queue and not self.motor.active:
            self.begin(ctx)
        if self.motor.active:
            result=self.motor.tick(dt)
            if self.last!=self.motor.state.revision:
                self.apply(ctx)
            if self.fixture:
                live=coordinates(self.skin)
                for s,f in self.fixture.items():
                    self.path_min[s]=min(self.path_min[s],self.probes[s].minimum(live,f.anchor,f.shape))
                    self.full_path_min[s]=min(self.full_path_min.get(s,0.),self.path_min[s])
            self.status=f"{self.segment.title()} · {result.progress:.0%}"
            if result.status=="reached":
                contact=self.evidence()
                if contact and self.segment=="closure":
                    self.status=" · ".join(f"{s.title()} {r['disposition'].lower().replace('_',' ')}"
                                          for s,r in contact.items())
                elif contact and not self.queue and any(p.closure is None for p in self.plan.values()):
                    self.status="Unreachable palm target"
                if self.case:
                    self.trace.append({"phase":self.segment,"motor":result.to_wire(),
                       "hand":self.model.hand_feedback(self.motor.state),"contact":contact})
            elif result.status in ("failed","cancelled"):
                self.status=result.status.title()
                self.queue.clear()
                self.case=None
            return 1/30
        if self.case:
            self.complete={"case":self.case,"segments":self.trace,"revision":self.motor.state.revision}
            self.case=None
            self.focus(ctx)
            if ctx.scene.ues23r1.loop:
                self.start(ctx)
                return .2
        return None

    def record(self,s):
        proof=self.complete
        if not proof or proof["case"]!=s.case or proof["revision"]!=self.motor.state.revision:
            proof=None
        if s.verdict!="NOT TESTED" and proof is None:
            raise ValueError("Complete the selected guide and save before moving again")
        marker=(s.case,s.verdict,s.note,self.motor.state.revision)
        if marker==self.saved:
            raise ValueError("This verdict is already saved for the same run")
        data=read(REPORT) if REPORT.is_file() else {"schema":"mk37.ues2.hand_r1_owner/1",
                        "publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":s.case,"owner_verdict":s.verdict,"note":s.note,
            "view":self.view,"side":s.side,"skin_only":bpy.data.objects["cloth1"].hide_get(),
            "corrective":not self.surface.shape.mute,"trace":proof})
        atomic_json(REPORT,data)
        self.saved=marker
        self.status=f"Saved {s.verdict}"


def tick():
    if CURRENT is None:
        return None
    try:
        result=CURRENT.advance(bpy.context)
    except (ValueError,RuntimeError,LinAlgError) as exc:
        CURRENT.status=str(exc)
        CURRENT.case=None
        CURRENT.queue.clear()
        result=None
    earlier.earlier.previous.redraw()
    return result


class Command(bpy.types.Operator):
    bl_idname="ues23r1.lab"
    bl_label="UES-2.3-R1 grasp review"
    action:StringProperty()

    @classmethod
    def poll(cls,context):
        return earlier.earlier.previous.EARLIER["session"]()

    def execute(self,context):
        global CURRENT
        s=context.scene.ues23r1
        a=self.action
        try:
            if a=="enter":
                if CURRENT or earlier.SESSION or earlier.earlier.SESSION:
                    raise ValueError("Exit the active review first")
                earlier.earlier.enter(context)
                try:
                    CURRENT=Review(context)
                except Exception:
                    earlier.earlier.leave(context)
                    raise
            elif CURRENT is None:
                return {"CANCELLED"}
            elif a=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                CURRENT.close()
                CURRENT=None
                earlier.earlier.leave(context)
            elif a in dict(VIEWS):
                CURRENT.view=a
                CURRENT.focus(context)
            elif a in ("skin","dressed"):
                earlier.earlier.previous.display(context,a=="skin")
            elif a=="compare":
                CURRENT.surface.shape.mute=not CURRENT.surface.shape.mute
                CURRENT.apply(context)
            elif a=="record":
                CURRENT.record(s)
            elif a=="pause":
                if CURRENT.motor.active or CURRENT.queue:
                    CURRENT.paused=not CURRENT.paused
                    CURRENT.status="Paused" if CURRENT.paused else "Resuming"
                    CURRENT.wake()
            elif a=="cancel":
                CURRENT.queue.clear()
                CURRENT.case=None
                CURRENT.complete=None
                CURRENT.paused=False
                CURRENT.motor.cancel(OWNER)
                CURRENT.wake()
            elif CURRENT.motor.active or CURRENT.queue:
                raise ValueError("Wait for the current segment or cancel")
            elif a=="reset":
                CURRENT.motor.reset(OWNER)
                CURRENT.remove_objects()
                CURRENT.complete=None
                CURRENT.apply(context)
                CURRENT.focus(context)
                CURRENT.status="Bind pose"
            elif a in ("review","fit"):
                CURRENT.start(context,manual=a=="fit")
            elif a=="palm":
                fingers=curl(s.curl) if s.curl else HandGoal().fingers
                targets={x:HandGoal(palm=(s.cup,s.arch),fingers=fingers) for x in CURRENT.selected(s)}
                CURRENT.complete=None
                CURRENT.queue=[("arch",HandMove(**targets,speed=round(s.speed,2)),{},{})]
                CURRENT.wake()
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,LinAlgError) as error:
            if CURRENT:
                CURRENT.status=str(error)
            self.report({"WARNING"},str(error))
            earlier.earlier.previous.redraw()
            return {"CANCELLED"}
        earlier.earlier.previous.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES23R1_PT_hand"
    bl_label="UES-2.3-R1 Hand Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"

    @classmethod
    def poll(cls,ctx):
        return earlier.earlier.previous.EARLIER["session"]()

    def draw(self,ctx):
        layout=self.layout
        def btn(box,label,a):
            box.operator(Command.bl_idname,text=label).action=a
        if CURRENT is None:
            btn(layout,"Open Palm and Grasp Review","enter")
            return
        s=ctx.scene.ues23r1
        btn(layout,"Exit to earlier Hand Lab","leave")
        layout.label(text=CURRENT.status)
        layout.prop(s,"side")
        guide=layout.box()
        guide.prop(s,"case",text="")
        btn(guide,"Run Guided Review","review")
        row=guide.row(align=True)
        btn(row,"Resume" if CURRENT.paused else "Pause","pause")
        btn(row,"Cancel","cancel")
        btn(row,"Reset","reset")
        guide.prop(s,"speed",slider=True)
        guide.prop(s,"loop")
        guide.prop(s,"verdict",text="")
        guide.prop(s,"note")
        btn(guide,"Save Owner Verdict","record")
        row=layout.row(align=True)
        for name,label in VIEWS:
            btn(row,label,name)
        row=layout.row(align=True)
        btn(row,"Skin","skin")
        btn(row,"Dressed","dressed")
        btn(layout,"Correction off · enable" if CURRENT.surface.shape.mute else "Correction on · compare off","compare")
        obj=layout.box()
        for p in ("shape","radius","length","angle","reach"):
            obj.prop(s,p)
        btn(obj,"Preview Object Fit","fit")
        palm=layout.box()
        for p in ("cup","arch","curl"):
            palm.prop(s,p,slider=True)
        btn(palm,"Apply Palm Targets","palm")


def main():
    def guard(original):
        def poll(cls,ctx):
            return CURRENT is None and original(ctx)
        return classmethod(poll)
    for k in (earlier.Command,earlier.Panel,earlier.earlier.Command,earlier.earlier.Panel):
        k.poll=guard(k.poll)
    earlier.main()
    for k in (Settings,Command,Panel):
        bpy.utils.register_class(k)
    bpy.types.Scene.ues23r1=PointerProperty(type=Settings)
    sys.modules["ues23r1_live"]=SimpleNamespace(
        current=lambda:CURRENT,report=REPORT,
        session_file=earlier.earlier.previous.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
