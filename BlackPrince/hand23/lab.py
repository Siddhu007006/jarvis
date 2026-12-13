"""Owner hand review in the existing, independently reopened Movement Lab."""
from dataclasses import replace
from math import radians
import os
from pathlib import Path
from random import Random
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bmesh
import bpy
from bpy.props import BoolProperty,EnumProperty,FloatProperty,PointerProperty,StringProperty
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix,Quaternion,Vector
import numpy as np
from numpy.linalg import LinAlgError

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.arm22 import lab as earlier
from BlackPrince.arm22.profile import ArmMove,ElbowGoal
from BlackPrince.hand23.contact import fixture, object_feedback, object_pose, oppose, opposition_feedback, preshape
from BlackPrince.hand23.profile import DIGITS,FINGER_LIMITS,PALM_LIMITS,THUMB_LIMITS,WRIST_LIMITS,HandGoal,HandMove,curl,engine
from BlackPrince.hand23.publication import PUBLISHED
from BlackPrince.hand23.surface import PalmCorrective,mirror
from BlackPrince.shoulder21.profile import SIDES,ShoulderGoal
from BlackPrince.ues.publication import atomic_json,read,sha

STAGE="ues23-lab"
REPORT=Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues23-{uuid4().hex}.json"
SESSION=None
GUIDES=(
    ("wrist","Wrist arcs","Flex, extend and deviate with the forearm held"),
    ("palm","Palm cup and flatten","Both MCP rows move with fingers uncurling independently"),
    ("finger","Finger joints","Sequential MCP, PIP, DIP, MCP spread and coordinated curl"),
    ("index","Thumb to index","Compare pad approach and reposition"),
    ("little","Thumb to little finger","Inspect the longer opposition path"),
    ("object","Generated object contacts","Fit the selected primitive and inspect static feedback"),
    ("combined","Shoulder, elbow and hands","Generate asymmetric objectives in the same motor"),
)
OBSERVE = [("palmar","Palm"),("dorsal","Back of hand"),("radial","Thumb side"),("quarter","¾")]


class Settings(bpy.types.PropertyGroup):
    side: EnumProperty(name="Actuate",items=[(s,s.title(),"") for s in (*SIDES,"both")],default="left")
    digit: EnumProperty(name="Digit",items=[(d,d.title(),"") for d in (*DIGITS,"thumb")])
    case: EnumProperty(name="Case",items=GUIDES)
    speed: FloatProperty(name="Speed",min=.15,max=.50,default=.42,precision=2)
    loop: BoolProperty(name="Loop guide")
    shape: EnumProperty(name="Object",items=[(v,v.title(),"") for v in ("cylinder","sphere","box")])
    radius: FloatProperty(name="Object radius / half width (mm)",min=12.,max=45.,default=23.,precision=1)
    reach: FloatProperty(name="Reach offset (mm)",min=20.,max=79.,default=68.,precision=1)
    synergy: FloatProperty(name="Coordinated finger curl",min=0.,max=1.,default=.55)
    arm: BoolProperty(name="Include elbow and forearm")
    note: StringProperty(name="Observation",maxlen=512)
    verdict: EnumProperty(name="Verdict",items=[(k,k.title(),"") for k in ("NOT TESTED","PASS","FAIL")])


WRIST_FIELDS=(("flex","Wrist flexion"),("deviation","Radial / ulnar deviation"))
PALM_FIELDS=(("cup","Transverse cup"),("arch","Longitudinal arch"))
FINGER_FIELDS=(("mcp","MCP flexion"),("pip","PIP flexion"),("dip","DIP flexion"),("spread","MCP spread"))
THUMB_FIELDS=(("cmc_flex","CMC flexion"),("cmc_ab","CMC palmar abduction"),("opposition","CMC opposition roll"),
              ("thumb_mcp","Thumb MCP flexion"),("thumb_ip","Thumb IP flexion"))
for _side in SIDES:
    for fields,limits in ((WRIST_FIELDS,WRIST_LIMITS),(PALM_FIELDS,PALM_LIMITS),
                          (FINGER_FIELDS,FINGER_LIMITS),(THUMB_FIELDS,THUMB_LIMITS),
                          ((("elbow","Elbow flexion"),("roll","Forearm pronation")),((0.,138.),(-70.,88.)))):
        for (prop,label),(lo,hi) in zip(fields,limits):
            Settings.__annotations__[f"{_side}_{prop}"]=FloatProperty(
                name=label,description="Degrees in the experimental anatomical chart",
                min=lo,max=hi,precision=1,default=0. if prop not in ("elbow","roll") else 45.)


def make_object(obj,spec):
    mesh=bpy.data.meshes.new("UES-2.3 contact fixture")
    primitive=bpy.data.objects.new("Contact fixture · "+obj,mesh)
    bpy.context.collection.objects.link(primitive)
    geom=bmesh.new()
    if spec.kind=="sphere":
        bmesh.ops.create_uvsphere(geom,u_segments=24,v_segments=12,radius=spec.radius)
    elif spec.kind=="cylinder":
        tr=Matrix.Rotation(radians(90),4,"X")
        bmesh.ops.create_cone(geom,cap_ends=True,cap_tris=False,segments=32,
                              radius1=spec.radius,radius2=spec.radius,depth=2.*spec.half_length,matrix=tr)
    else:
        scale=Matrix.Diagonal((2*spec.radius,2*spec.half_length,2*spec.radius,1.))
        bmesh.ops.create_cube(geom,size=1.,matrix=scale)
    geom.to_mesh(mesh)
    geom.free()
    primitive.display_type="WIRE"
    primitive.show_in_front=True
    primitive.hide_select=True
    return primitive


class Review:
    def __init__(self,context):
        self.motor=engine(earlier.previous.MODEL)
        self.model=self.motor.kinematics.anatomy
        self.surface=PalmCorrective(bpy.data.objects["body"],earlier.previous.rig(),self.model)
        self.under=earlier.SESSION
        self.objects={}
        self.fixture={}
        self.contacts={}
        self.queue=[]
        self.trace=[]
        self.complete=None
        self.case=None
        self.clock=monotonic()
        self.paused=False
        self.last=-1
        self.status="Ready"
        self.view="quarter"
        self.upstream=None
        self.fixture_draws=0
        self.draw_handle=None
        try:
            self.apply(context)
            self.focus(context)
            self.draw_handle=bpy.types.SpaceView3D.draw_handler_add(
                self.draw_fixtures,(),"WINDOW","POST_VIEW")
        except Exception:
            self.surface.close()
            raise

    def remove_objects(self):
        for obj in self.objects.values():
            data=obj.data
            bpy.data.objects.remove(obj,do_unlink=True)
            bpy.data.meshes.remove(data)
        self.objects.clear()
        self.fixture.clear()

    def mark_objects(self,fixtures):
        self.remove_objects()
        self.fixture=fixtures.copy()
        for side,spec in fixtures.items():
            self.objects[side]=make_object(side,spec)

    def draw_fixtures(self):
        if not self.objects:
            return
        shader=gpu.shader.from_builtin("UNIFORM_COLOR")
        depth=gpu.state.depth_test_get()
        try:
            gpu.state.depth_test_set("NONE")
            shader.bind()
            for side,obj in self.objects.items():
                points=[obj.matrix_world@obj.data.vertices[i].co
                        for edge in obj.data.edges for i in edge.vertices]
                shader.uniform_float("color",(.35,.85,1.,.82) if side=="left" else (1.,.59,.34,.82))
                batch_for_shader(shader,"LINES",{"pos":points}).draw(shader)
            self.fixture_draws+=1
        finally:
            gpu.state.depth_test_set(depth)

    def close(self):
        if self.draw_handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.draw_handle,"WINDOW")
            self.draw_handle=None
        self.remove_objects()
        self.surface.close()

    def apply(self,context):
        motor=self.motor
        mirror(earlier.previous.rig(),motor)
        pose=motor.state.pose.transforms
        shoulder=tuple(pose[k] for k in sorted(self.model.shoulders.preview))
        self.surface.shape.value=0.
        if shoulder!=self.upstream:
            earlier.previous.CORRECTIVE.update(context,neutral=shoulder==tuple(
                self.model.bind[k] for k in sorted(self.model.shoulders.preview)))
            self.upstream=shoulder
        self.under.shape.update(context,self.model.goals(motor.state))
        self.surface.update(context,motor)
        for side,obj in self.objects.items():
            spec=self.fixture[side]
            wrist=pose[self.model.hands[side].wrist]
            obj.location=wrist.point(spec.center)
            from BlackPrince.ues.anatomy import multiply
            x,y,z,w=multiply(wrist.orientation_xyzw,spec.orientation)
            obj.rotation_mode="QUATERNION"
            obj.rotation_quaternion=Quaternion((w,x,y,z))
        self.last=motor.state.revision

    def focus(self,context):
        selected=context.scene.ues23.side
        sides=SIDES if selected=="both" else (selected,)
        pose=self.motor.state.pose.transforms
        f=self.model.hands[sides[0]]
        wrist=pose[f.wrist]
        center=sum((Vector(pose[self.model.hands[s].wrist].point(tuple(.067*x for x in self.model.hands[s].axis)))
                   for s in sides),Vector())/len(sides)
        dirs={"palmar":f.palmar,"dorsal":tuple(-x for x in f.palmar),"radial":f.radial,
              "quarter":tuple(a+b*.73+c*.3 for a,b,c in zip(f.palmar,f.radial,f.axis))}
        from BlackPrince.ues.anatomy import rotate
        direction=Vector(rotate(wrist.orientation_xyzw,dirs[self.view]))
        for area in context.screen.areas if context.screen else ():
            if area.type=="VIEW_3D":
                space=area.spaces.active.region_3d
                space.view_location=center
                space.view_rotation=direction.to_track_quat("Z","Y")
                space.view_perspective="ORTHO"
                distance=(Vector(pose[self.model.hands["left"].wrist].position_m)-
                          Vector(pose[self.model.hands["right"].wrist].position_m)).length
                space.view_distance=.42 if len(sides)==1 else max(.60,distance*1.45)

    def wake(self):
        self.clock=monotonic()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.012)

    def submit(self,move,spec=None):
        fixtures={s:c[1] for s,c in (spec or {}).items() if c[0]=="object"}
        if fixtures!=self.fixture:
            self.mark_objects(fixtures)
        self.contacts=spec or {}
        result=self.motor.submit(STAGE,move.compile(self.motor))
        if result.status!="accepted":
            raise ValueError(result.reason or result.status)
        self.status="Moving"
        return result

    def evaluate_contacts(self):
        evidence={}
        goals=self.model.hand_goals(self.motor.state)
        for s,(kind,data) in self.contacts.items():
            frame=self.model.hands[s]
            if kind=="object":
                evidence[s]=object_feedback(frame,goals[s],data)
            else:
                evidence[s]=opposition_feedback(frame,goals[s],data["digit"],
                    pad_offset=np.asarray(data["target_offset_palm_m"]))
        return evidence

    def motion(self,context,case):
        settings=context.scene.ues23
        sides=SIDES if settings.side=="both" else (settings.side,)
        speed=round(settings.speed,2)
        contact_pre=HandGoal(palm=(15.,6.),fingers=curl(.6))
        zero=HandGoal()
        selected=lambda spec: {s:spec for s in sides}
        cases=[]
        if case=="wrist":
            cases=[(selected(HandGoal(wrist=w)),None,{}) for w in ((50.,9.),(-44.,-11.),(15.,-29.),(10.,18.))]
        elif case=="palm":
            cases=[(selected(HandGoal(palm=p)),None,{}) for p in ((23.,15.),(0.,-8.),(17.,3.))]
        elif case=="finger":
            cases=[(selected(zero.finger("index",*q)),None,{})
                   for q in ((60.,0.,0.,0.),(15.,74.,0.,0.),(15.,12.,55.,0.),(0.,0.,0.,16.))]
            cases.append((selected(HandGoal(fingers=curl(.83),palm=(12.,6.))),None,{}))
        elif case in DIGITS:
            poses,feedback,clearance,clearance_trace={},{},{},{}
            for side in sides:
                poses[side],out=oppose(self.model.hands[side],contact_pre,case)
                feedback[side]=("opposition",out)
                open_hand=replace(contact_pre,fingers=curl(.15))
                clearance[side],result=oppose(self.model.hands[side],open_hand,case,clearance_m=.0045)
                clearance_trace[side]=("opposition",result)
            cases=[(selected(HandGoal(fingers=curl(.13))),None,{}),(poses,None,feedback),
                   (clearance,None,clearance_trace)]
        elif case=="object":
            size=settings.radius/1000.
            specs={s:fixture(self.model.hands[s],settings.shape,size,settings.reach/1000.) for s in sides}
            planned={s:object_pose(self.model.hands[s],preshape(size),obj)[0] for s,obj in specs.items()}
            contacts={s:("object",obj) for s,obj in specs.items()}
            cases=[(selected(HandGoal(fingers=curl(.14))),None,contacts),(planned,None,contacts)]
        elif case=="combined":
            rng=Random(372319)
            for _ in range(3):
                upper=[ShoulderGoal(rng.uniform(55.,78.),rng.uniform(47.,77.),rng.uniform(-10.,10.)) for s in SIDES]
                elbow=[ElbowGoal(rng.uniform(45.,115.),rng.uniform(-40.,62.)) for s in SIDES]
                arms=ArmMove(*[v if s in sides else None for s,v in zip(SIDES,elbow)],
                             *[v if s in sides else None for s,v in zip(SIDES,upper)])
                poses={s:HandGoal((rng.uniform(-31.,33.),rng.uniform(-11.,11.)),(13.,8.),
                                  curl(rng.uniform(.2,.76)),(18.,29.,22.,16.,24.)) for s in sides}
                cases.append((poses,arms,{}))
        return [(HandMove(**poses,arm=arm,speed=speed),meta) for poses,arm,meta in cases]

    def start(self,context):
        self.case=context.scene.ues23.case
        self.queue=self.motion(context,self.case)
        self.trace=[]
        self.complete=None
        self.paused=False
        self.wake()

    def advance(self,context):
        now=monotonic()
        dt,self.clock=min(.05,max(0.,now-self.clock)),now
        if self.paused:
            return .15
        if not self.motor.active and self.queue:
            move,spec=self.queue.pop(0)
            self.submit(move,spec)
            if self.case:
                self.trace.append({})
        if self.motor.active:
            result=self.motor.tick(dt)
            if self.last!=self.motor.state.revision:
                self.apply(context)
            self.status=f"{result.status.title()} {result.progress:.0%}"
            if result.status=="reached":
                contact=self.evaluate_contacts()
                if contact:
                    labels={"STATIC_CONTACT":"static proxy contact","PROXY_CONTACT":"proxy pad target",
                            "PROXY_CLEARANCE_TARGET":"proxy clearance target","PROXY_OVERLAP":"proxy overlap",
                            "UNREACHED":"unreached"}
                    self.status=" · ".join(f"{s.title()} {labels[p['static_status']]}" for s,p in contact.items())
                if self.case:
                    self.trace[-1]={"motor":result.to_wire(),
                                    "anatomy":self.model.hand_feedback(self.motor.state),"contact":contact}
            elif result.status in ("failed","cancelled"):
                self.queue.clear()
                self.case=None
            return 1/30
        if self.case:
            self.complete={"case":self.case,"segments":self.trace,"revision":self.motor.state.revision}
            self.case=None
            self.focus(context)
            if context.scene.ues23.loop:
                self.start(context)
                return .2
        return None

    def notes(self,args):
        proof=self.complete
        if (not proof or proof["case"]!=args.case or proof["revision"]!=self.motor.state.revision):
            proof=None
        if args.verdict!="NOT TESTED" and not proof:
            raise ValueError("Complete the selected guide and save before changing pose")
        data=read(REPORT) if REPORT.is_file() else {
            "schema":"mk37.ues2.hand_owner/1","publication_sha256":sha(PUBLISHED),"observations":[]}
        data["observations"].append({"case":args.case,"owner_verdict":args.verdict,"view":self.view,
             "side":args.side,"skin_only":bpy.data.objects["cloth1"].hide_get(),
             "palm_corrective":not self.surface.shape.mute,"note":args.note,"trace":proof})
        atomic_json(REPORT,data)
        self.status=f"Saved {args.verdict}"


def tick():
    if SESSION is None:
        return None
    try:
        interval=SESSION.advance(bpy.context)
    except (ValueError,RuntimeError,LinAlgError) as exc:
        SESSION.status=str(exc)
        SESSION.queue.clear()
        SESSION.case=None
        interval=None
    earlier.previous.redraw()
    return interval


class Command(bpy.types.Operator):
    bl_idname="ues23.lab"
    bl_label="UES-2.3 hand review"
    action:StringProperty()

    @classmethod
    def poll(cls,context):
        return earlier.previous.EARLIER["session"]()

    def execute(self,context):
        global SESSION
        s=context.scene.ues23
        action=self.action
        try:
            if action=="enter":
                if SESSION or earlier.SESSION:
                    raise ValueError("Exit the active anatomy review first")
                earlier.enter(context)
                try:
                    SESSION=Review(context)
                except Exception:
                    earlier.leave(context)
                    raise
            elif SESSION is None:
                return {"CANCELLED"}
            elif action=="leave":
                if bpy.app.timers.is_registered(tick):
                    bpy.app.timers.unregister(tick)
                SESSION.close()
                SESSION=None
                earlier.leave(context)
            elif action in dict(OBSERVE):
                SESSION.view=action
                SESSION.focus(context)
            elif action in ("skin","dressed"):
                earlier.previous.display(context,action=="skin")
            elif action=="compare":
                SESSION.surface.shape.mute=not SESSION.surface.shape.mute
                SESSION.apply(context)
            elif action=="record":
                SESSION.notes(s)
            elif action=="pause":
                if SESSION.motor.active or SESSION.queue:
                    SESSION.paused=not SESSION.paused
                    SESSION.status="Paused" if SESSION.paused else "Resuming"
                    SESSION.wake()
            elif action=="cancel":
                SESSION.queue.clear()
                SESSION.case=None
                SESSION.complete=None
                SESSION.paused=False
                SESSION.motor.cancel(STAGE)
                SESSION.wake()
            elif SESSION.motor.active or SESSION.queue:
                raise ValueError("Wait for the current segment or cancel the guide")
            elif action=="review":
                SESSION.start(context)
            elif action=="reset":
                SESSION.motor.reset(STAGE)
                SESSION.complete=None
                SESSION.remove_objects()
                SESSION.apply(context)
                SESSION.focus(context)
                SESSION.status="Bind pose"
            elif action in ("manual","curl","oppose","object"):
                goals=SESSION.model.hand_goals(SESSION.motor.state)
                chosen={}
                arms={}
                for side in SIDES:
                    if s.side not in (side,"both"):
                        continue
                    val=lambda fields:tuple(getattr(s,f"{side}_{prop}") for prop,_ in fields)
                    h=goals[side]
                    if action=="manual":
                        h=replace(h,wrist=val(WRIST_FIELDS),palm=val(PALM_FIELDS))
                        h=replace(h,thumb=val(THUMB_FIELDS)) if s.digit=="thumb" else h.finger(s.digit,*val(FINGER_FIELDS))
                    elif action=="curl":
                        h=replace(h,fingers=curl(s.synergy))
                    chosen[side]=h
                    if s.arm:
                        arms[side]=ElbowGoal(getattr(s,f"{side}_elbow"),getattr(s,f"{side}_roll"))
                specs={}
                if action in ("oppose","object"):
                    for side,h in list(chosen.items()):
                        frame=SESSION.model.hands[side]
                        if action=="oppose":
                            if s.digit not in DIGITS:
                                raise ValueError("Choose an opposing fingertip")
                            chosen[side],record=oppose(frame,h,s.digit)
                            specs[side]=("opposition",record)
                        else:
                            obj=fixture(frame,s.shape,s.radius/1000.,s.reach/1000.)
                            chosen[side],record=object_pose(frame,h,obj)
                            specs[side]=("object",obj)
                SESSION.submit(HandMove(**chosen,arm=ArmMove(**arms) if arms else None,
                                         speed=round(s.speed,2)),specs)
                SESSION.complete=None
                SESSION.wake()
            else:
                return {"CANCELLED"}
        except (ValueError,RuntimeError,LinAlgError) as exc:
            if SESSION:
                SESSION.status=str(exc)
            self.report({"WARNING"},str(exc))
            earlier.previous.redraw()
            return {"CANCELLED"}
        earlier.previous.redraw()
        return {"FINISHED"}


class Panel(bpy.types.Panel):
    bl_idname="UES23_PT_hand"
    bl_label="UES-2.3 Hand Anatomy Lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"

    @classmethod
    def poll(cls,context):
        return earlier.previous.EARLIER["session"]()

    def draw(self,context):
        box=self.layout
        def button(area,text,action):
            area.operator(Command.bl_idname,text=text).action=action
        if SESSION is None:
            button(box,"Open Hand Review","enter")
            return
        s=context.scene.ues23
        button(box,"Exit to earlier Anatomy Lab","leave")
        box.label(text=SESSION.status)
        guide=box.box()
        guide.prop(s,"side")
        guide.prop(s,"case",text="")
        button(guide,"Run Selected Review","review")
        row=guide.row(align=True)
        button(row,"Resume" if SESSION.paused else "Pause","pause")
        button(row,"Cancel After Segment","cancel")
        button(row,"Reset","reset")
        guide.prop(s,"speed",slider=True)
        guide.prop(s,"loop")
        guide.prop(s,"verdict",text="")
        guide.prop(s,"note")
        button(guide,"Save Owner Verdict","record")
        row=box.row(align=True)
        for key,title in OBSERVE:
            button(row,title,key)
        row=box.row(align=True)
        button(row,"Skin","skin")
        button(row,"Dressed","dressed")
        button(box,"Palm correction off · enable" if SESSION.surface.shape.mute else "Palm correction on · compare off","compare")
        obj=box.box()
        obj.prop(s,"shape")
        obj.prop(s,"radius")
        obj.prop(s,"reach")
        button(obj,"Fit Object · Static Only","object")
        box.prop(s,"digit")
        box.prop(s,"arm")
        for side in SIDES if s.side=="both" else (s.side,):
            group=box.box()
            group.label(text=side.title())
            for field,_ in (*WRIST_FIELDS,*PALM_FIELDS,*(THUMB_FIELDS if s.digit=="thumb" else FINGER_FIELDS)):
                group.prop(s,f"{side}_{field}",slider=True)
            if s.arm:
                group.prop(s,f"{side}_elbow",slider=True)
                group.prop(s,f"{side}_roll",slider=True)
        row=box.row(align=True)
        button(row,"Apply Joint Targets","manual")
        button(row,"Oppose Selected Fingertip","oppose")
        box.prop(s,"synergy",slider=True)
        button(box,"Apply Coordinated Curl","curl")


def main():
    def guard(original):
        def poll(cls,context):
            return SESSION is None and original(context)
        return classmethod(poll)
    for cls in (earlier.Command,earlier.Panel):
        cls.poll=guard(cls.poll)
    earlier.main()
    for cls in (Settings,Command,Panel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues23=PointerProperty(type=Settings)
    sys.modules["ues23_live_lab"]=SimpleNamespace(current=lambda:SESSION,report=REPORT,
        session_file=earlier.previous.LEGACY["BASE"]["SESSION_FILE"])


if __name__=="__main__":
    main()
