"""Add a continuous control panel to the disposable Black Prince Movement Lab."""
from math import degrees, radians
import os
from pathlib import Path
import runpy
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, PointerProperty, StringProperty
from mathutils import Matrix, Quaternion, Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent), str(ROOT/"movement_lab")]

from BlackPrince.ues.motor import FrameGoal, JointGoal
from BlackPrince.ues.publication import atomic_json, read
from BlackPrince.ues1.kinematics import Contact, Plane, Probe, Target, rotation
from BlackPrince.ues1.motion import ContinuousMotor, Move

BASE = runpy.run_path(str(ROOT/"ues/preview.py"), run_name="blackprince_ues1_base")
ENGINE = ContinuousMotor(BASE["BODY"])
BIND = ENGINE.state.pose.transforms
OWNER = "ues1.local-movement-lab"
REPORT = Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues1-{uuid4().hex}.json"
EFFECTORS = {
    "joint.left_hand": ("Left hand", "joint.left_upper_arm", .075),
    "joint.right_hand": ("Right hand", "joint.right_upper_arm", .075),
    "joint.left_foot": ("Left foot", "joint.left_upper_leg", .09),
    "joint.right_foot": ("Right foot", "joint.right_upper_leg", .09),
    "joint.head": ("Head", "joint.neck", .065),
}
OPTIONS = [(key, row[0], "") for key,row in EFFECTORS.items()]
ENABLED = False
DIRTY = False
ARMED = False
BUSY = False
MESSAGE = ""
PREVIOUS = 0.
LAST_SUBMIT = 0.
DEMO = []
DISPLAYED = 0


def session():
    return BASE["session"]()


def active():
    return ENABLED and session()


def active_base():
    return BASE["activate"].__globals__["SAVED"] is not None


def changed(_settings, _context):
    global DIRTY
    if active() and ARMED and not BUSY:
        DIRTY = True


class MotionSettings(bpy.types.PropertyGroup):
    mode: EnumProperty(name="Control", items=[
        ("TARGETS","Position targets","Drag one or two probe targets"),
        ("JOINT","Local joint","Actuate one supported joint"),
    ], update=changed)
    first: EnumProperty(name="Target A", items=OPTIONS, update=changed)
    second: EnumProperty(name="Target B", items=OPTIONS, default="joint.right_foot", update=changed)
    both: BoolProperty(name="Enable target B", update=changed)
    offset1: FloatVectorProperty(name="A offset (m)", size=3, min=-.2, max=.2, precision=3, update=changed)
    offset2: FloatVectorProperty(name="B offset (m)", size=3, min=-.2, max=.2, precision=3, update=changed)
    speed: FloatProperty(name="Speed", default=1., min=.15, max=1.5, update=changed)
    angle: FloatProperty(name="Local angle (°)", min=-6., max=6., precision=1, update=changed)
    axis: EnumProperty(name="Local axis",items=[(a,a,"") for a in "XYZ"],update=changed)
    surface: EnumProperty(name="A plane", items=[
        ("FREE","Free","No plane constraint"),
        ("CLEAR","Clearance","Keep A at or above the diagnostic plane"),
        ("CONTACT","Contact","Place A on the diagnostic plane"),
    ],update=changed)
    verdict: EnumProperty(name="Owner verdict",items=[(v,v.title(),"") for v in ("NOT TESTED","PASS","FAIL")])
    note: StringProperty(name="Observation", maxlen=512)


def probe(key):
    return Probe(key, (0., EFFECTORS[key][2], 0.))


def chain(key):
    return EFFECTORS[key][1],key


def position(key, offset):
    start = probe(key).position(BIND)
    return tuple(value + float(delta) for value,delta in zip(start,offset))


def plan(scene):
    state = scene.ues1
    constraints = ()
    if state.mode=="JOINT":
        key = scene.ues0.joint
        if key not in ENGINE.kinematics.indices:
            raise ValueError("This segment is inspection only")
        q = rotation(tuple(radians(state.angle) if axis==state.axis else 0. for axis in "XYZ"))
        targets = (Target(JointGoal(key,q)),)
    else:
        selected = (state.first,state.second) if state.both else (state.first,)
        if len(set(selected))!=len(selected):
            raise ValueError("Select different segments for A and B")
        items = []
        for i,key in enumerate(selected):
            anchor = probe(key)
            goal = position(key,state.offset1 if i==0 else state.offset2)
            if i==0 and state.surface!="FREE":
                height = anchor.position(BIND)[2]-.015
                wall = Plane(anchor,(0.,0.,1.),height,"A diagnostic plane")
                if state.surface=="CONTACT":
                    items.append(Contact(wall,(goal[0],goal[1],height),chain(key)))
                    continue
                constraints = (wall,)
            items.append(Target(FrameGoal(key,goal,local_point_m=anchor.local_point_m),chain(key)))
        targets = tuple(items)
    return Move(uuid4().hex,targets,float(state.speed),constraints)


def submit(scene):
    global MESSAGE, DIRTY, LAST_SUBMIT
    DIRTY = False
    LAST_SUBMIT = monotonic()
    result = ENGINE.submit(OWNER,plan(scene))
    MESSAGE = result.reason
    return result


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=="VIEW_3D":
                area.tag_redraw()


def apply_pose():
    global DISPLAYED
    state = ENGINE.state
    for key in ENGINE.kinematics.actuators:
        bone = BASE["rig"]().pose.bones[ENGINE.kinematics.anatomy.segments[key].bone]
        x,y,z,w = state.joints[key].orientation_xyzw
        bone.rotation_quaternion = Quaternion((w,x,y,z))
    bpy.context.view_layer.update()
    DISPLAYED = state.revision


def step(now):
    global PREVIOUS, MESSAGE, DIRTY
    scene = bpy.context.scene
    if DIRTY and now-LAST_SUBMIT >= .12:
        try:
            submit(scene)
        except (ValueError,PermissionError) as exc:
            MESSAGE = str(exc)
            DIRTY = False
    result = ENGINE.tick(max(0.,min(now-PREVIOUS,60.)))
    PREVIOUS = now
    if DISPLAYED!=ENGINE.state.revision:
        apply_pose()
    if DEMO and result.status in ("reached","unreachable","limited","failed"):
        speed, targets = DEMO.pop(0)
        demo_move(scene,speed,targets)
    redraw()
    return result


def timer():
    global ENABLED, MESSAGE, ARMED
    if not active():
        ENABLED = ARMED = False
        return None
    try:
        step(monotonic())
    except Exception as exc:
        # Stop new requests. Return to legacy only through its restoring exit.
        ARMED = False
        MESSAGE = f"Movement update failed ({type(exc).__name__})"
        redraw()
        return None
    return 1/30


def enter(context):
    global ENABLED, PREVIOUS
    if active_base():
        raise ValueError("Exit UES-0 preview before starting UES-1")
    BASE["activate"](context)
    ENABLED = True
    ENGINE.reset(OWNER)
    apply_pose()
    PREVIOUS = monotonic()
    if not bpy.app.timers.is_registered(timer):
        bpy.app.timers.register(timer,first_interval=.03)


def leave(context):
    global ENABLED, ENGINE, ARMED, DIRTY, MESSAGE
    ENABLED = ARMED = DIRTY = False
    DEMO.clear()
    if bpy.app.timers.is_registered(timer):
        bpy.app.timers.unregister(timer)
    BASE["deactivate"](context)
    ENGINE = ContinuousMotor(BASE["BODY"])
    MESSAGE = ""


def demo_move(scene,speed,values):
    global BUSY, ARMED, DIRTY
    settings = scene.ues1
    kin = ENGINE.kinematics
    tested = kin.bind()
    for joint, angles in values.items():
        tested[kin.indices[joint]] = [radians(value) for value in angles]
    solved = kin.forward(tested)
    BUSY = True
    try:
        settings.mode = "TARGETS"
        settings.first,settings.second = "joint.left_hand","joint.right_foot"
        settings.both = True
        settings.surface = "FREE"
        settings.speed = speed
        for key,prop in ((settings.first,"offset1"),(settings.second,"offset2")):
            p = probe(key)
            setattr(settings,prop,tuple(x-y for x,y in zip(p.position(solved),p.position(BIND))))
    finally:
        BUSY = False
    ARMED = True
    DIRTY = False
    return submit(scene)


def demo(scene):
    a = {"joint.left_upper_arm": (2.5,0.,-2.), "joint.right_upper_leg":(-2.,0.,2.5)}
    b = {"joint.left_upper_arm": (-2.,.7,1.8), "joint.right_upper_leg":(2.5,0.,-1.8)}
    DEMO[:] = [(1.25,b),(.85,{})]
    return demo_move(scene,.65,a)


class LabCommand(bpy.types.Operator):
    bl_idname = "ues1.control"
    bl_label = "UES-1 movement control"
    action: StringProperty()

    @classmethod
    def poll(cls,context):
        return session()

    def execute(self,context):
        global ARMED, DIRTY, MESSAGE
        scene = context.scene
        try:
            if self.action=="enter":
                enter(context)
            elif not active():
                return {"CANCELLED"}
            elif self.action=="exit":
                leave(context)
            elif self.action=="move":
                DEMO.clear()
                ARMED = True
                submit(scene)
            elif self.action=="demo":
                demo(scene)
            elif self.action in ("pause","cancel"):
                DEMO.clear()
                ARMED = DIRTY = False
                (ENGINE.pause if self.action=="pause" else ENGINE.cancel)(OWNER)
            elif self.action=="resume":
                result = ENGINE.resume(OWNER)
                ARMED = result.status=="accepted"
            elif self.action=="reset":
                ENGINE.reset(OWNER)
                ARMED = DIRTY = False
                DEMO.clear()
                MESSAGE = ""
                apply_pose()
            elif self.action=="focus":
                key = scene.ues0.joint
                if key in BASE["BODY"].segments:
                    BASE["focus"](context,key)
            elif self.action=="record":
                state = scene.ues1
                data = read(REPORT) if REPORT.is_file() else {"schema":"mk37.ues1.owner/1",
                    "source_master":BASE["BODY"].source_sha256,"observations":[]}
                data["observations"].append({"verdict":state.verdict,"note":state.note,
                    "mode":state.mode,"target_a":state.first,"target_b":state.second if state.both else None,
                    "joint":scene.ues0.joint,"speed":state.speed,"feedback":ENGINE.feedback.to_wire()})
                atomic_json(REPORT,data)
                self.report({"INFO"},f"Saved {REPORT.name}")
            else:
                return {"CANCELLED"}
        except (ValueError,PermissionError,KeyError) as error:
            MESSAGE = str(error)
            self.report({"WARNING"},MESSAGE)
            return {"CANCELLED"}
        redraw()
        return {"FINISHED"}


class TargetGizmos(bpy.types.GizmoGroup):
    bl_idname = "UES1_GGT_targets"
    bl_label = "UES-1 drag targets"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"3D","PERSISTENT","SHOW_MODAL_ALL"}

    @classmethod
    def poll(cls,context):
        return active() and context.scene.ues1.mode=="TARGETS"

    def setup(self,context):
        self.handles = []
        for prop,color in (("offset1",(.15,.75,1.)),("offset2",(1.,.58,.19))):
            handle = self.gizmos.new("GIZMO_GT_move_3d")
            handle.draw_style = "RING_2D"
            handle.scale_basis = .08
            handle.line_width = 3.
            handle.color,handle.alpha = color,.85
            handle.color_highlight,handle.alpha_highlight = (1.,1.,1.),1.
            handle.use_draw_modal = True
            handle.target_set_prop("offset",context.scene.ues1,prop)
            self.handles.append(handle)

    def draw_prepare(self,context):
        state = context.scene.ues1
        rig = BASE["rig"]()
        for handle,key in zip(self.handles,(state.first,state.second)):
            handle.matrix_basis = rig.matrix_world @ Matrix.Translation(Vector(position(key,(0.,0.,0.))))
        self.handles[1].hide = not state.both


def button(layout,label,action):
    layout.operator(LabCommand.bl_idname,text=label).action = action


class MotionPanel(bpy.types.Panel):
    bl_label = "UES-1 Physical Control"
    bl_idname = "UES1_PT_motion"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Black Prince"

    @classmethod
    def poll(cls,context):
        return session()

    def draw(self,context):
        layout = self.layout
        if not active():
            button(layout,"Enable UES-1","enter")
            return
        state = context.scene.ues1
        inspect = context.scene.ues0
        layout.label(text="Diagnostic range · anatomy unqualified")
        button(layout,"Exit to legacy","exit")
        layout.prop(state,"mode",expand=True)
        if state.mode=="TARGETS":
            layout.prop(state,"first")
            layout.prop(state,"offset1")
            layout.prop(state,"surface")
            layout.prop(state,"both")
            if state.both:
                layout.prop(state,"second")
                layout.prop(state,"offset2")
        else:
            layout.prop(inspect,"region")
            layout.prop(inspect,"joint")
            if inspect.joint in ENGINE.kinematics.indices:
                layout.prop(state,"axis",expand=True)
                layout.prop(state,"angle",slider=True)
            else:
                layout.label(text="Inspection only")
            button(layout,"Focus joint","focus")
        layout.prop(state,"speed",slider=True)
        row = layout.row(align=True)
        button(row,"Move / Update","move")
        button(row,"Auto demo","demo")
        row = layout.row(align=True)
        button(row,"Pause","pause")
        button(row,"Resume","resume")
        button(row,"Cancel","cancel")
        button(layout,"Reset at rest","reset")
        feedback = ENGINE.feedback
        progress = f"{feedback.progress:.0%}"
        layout.label(text=f"{feedback.status.title()} · {progress} · Rev {feedback.pose_revision}")
        if MESSAGE:
            layout.label(text=MESSAGE)
        for residual in feedback.residuals:
            errors = []
            if residual.position_m is not None:
                errors.append(f"{1000*residual.position_m:.1f} mm")
            if residual.orientation_rad is not None:
                errors.append(f"{degrees(residual.orientation_rad):.1f}°")
            layout.label(text=f"{residual.segment.split('.')[-1]}  {' / '.join(errors)}")
        for label,clearance in feedback.clearance_m:
            layout.label(text=f"{label}: {1000*clearance:.1f} mm")
        layout.prop(state,"verdict")
        layout.prop(state,"note")
        button(layout,"Save observation","record")


def main():
    def allow_ues0(cls,context):
        return session() and not active()
    for cls in (BASE["ReviewCommand"],BASE["ReviewPanel"]):
        cls.poll = classmethod(allow_ues0)
    BASE["setup"]()
    for cls in (MotionSettings,LabCommand,TargetGizmos,MotionPanel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues1 = PointerProperty(type=MotionSettings)
    if not bpy.app.background:
        bpy.app.timers.register(BASE["sidebar"],first_interval=.25)
    # Native smoke can access the exact instance which Blender registered.
    sys.modules["ues1_live_lab"] = SimpleNamespace(
        engine=lambda: ENGINE, active=active, apply_pose=apply_pose, gizmos=TargetGizmos,
        owner=OWNER, report=REPORT, session_file=BASE["SESSION_FILE"], rig=BASE["rig"],
        demo=demo, submit=submit, probe=probe, chain=chain,
    )


if __name__=="__main__":
    main()
