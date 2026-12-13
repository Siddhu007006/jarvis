"""Add a continuous control panel to the disposable Black Prince Movement Lab."""
from math import cos, degrees, radians, sin, tau
import os
from pathlib import Path
import runpy
import sys
from textwrap import wrap
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, PointerProperty, StringProperty
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Quaternion, Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent), str(ROOT/"movement_lab")]

from BlackPrince.ues.motor import JointGoal
from BlackPrince.ues.publication import atomic_json, read
from BlackPrince.ues1.kinematics import Target, rotation
from BlackPrince.ues1.motion import ContinuousMotor, Move
from BlackPrince.ues1.review import (
    BY_CASE, CASES, HANDLES, LOCAL_DEMOS, DemoRun, chain_for, diagnostic_envelope, joint_example,
    positioned_move, probe_for, recommend, rejection_hint,
)

BASE = runpy.run_path(str(ROOT/"ues/preview.py"), run_name="blackprince_ues1_base")
ENGINE = ContinuousMotor(BASE["BODY"])
BIND = ENGINE.state.pose.transforms
OWNER = "ues1.local-movement-lab"
REPORT = Path(os.environ["BLACKPRINCE_UES0_OWNER"])/f"ues1-{uuid4().hex}.json"
OPTIONS = [(key, value[0], "") for key,value in HANDLES.items()]
OPTIONS += [(key,key.split(".")[-1].replace("_"," ").title(),"")
            for key in ENGINE.kinematics.actuators if key not in HANDLES]
ENABLED = False
DIRTY = False
ARMED = False
BUSY = False
MESSAGE = ""
PREVIOUS = 0.
LAST_SUBMIT = 0.
DEMO = []
DISPLAYED = 0
CHECK = "Drag a target to check it"
RUN = None
DRAW_HANDLE = None
BOUNDS_DRAWN = 0
RATINGS = {}
RING_COLORS = ((.15,.75,1.),(1.,.58,.19))


def session():
    return BASE["session"]()


def active():
    return ENABLED and session()


def active_base():
    return BASE["activate"].__globals__["SAVED"] is not None


def changed(_settings, _context):
    global DIRTY
    if active() and not BUSY and not running_demo():
        DIRTY = True


def running_demo():
    return RUN is not None and RUN.status == "running"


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
    boundaries: BoolProperty(name="Show diagnostic bounds",default=True)
    advanced: BoolProperty(name="Manual coordinates and plane",default=False)
    review_case: EnumProperty(name="Test",items=[(case.key,case.label,case.observation) for case in CASES])
    guided: BoolProperty(name="Guided review",default=True)
    show_review: BoolProperty(name="Show demonstrations",default=True)
    slow: BoolProperty(name="Slow demo (⅓ speed)")


def probe(key):
    return probe_for(ENGINE.kinematics,key)


def chain(key):
    return chain_for(ENGINE.kinematics,key)


def position(key, offset):
    start = probe(key).position(BIND)
    return tuple(value + float(delta) for value,delta in zip(start,offset))


def plan(scene):
    state = scene.ues1
    if state.mode=="JOINT":
        key = scene.ues0.joint
        if key not in ENGINE.kinematics.indices:
            raise ValueError("This segment is inspection only")
        q = rotation(tuple(radians(state.angle) if axis==state.axis else 0. for axis in "XYZ"))
        return Move(uuid4().hex,(Target(JointGoal(key,q)),),float(state.speed))
    keys = selected(state)
    points = tuple((key,position(key,offset)) for key,offset in zip(keys,(state.offset1,state.offset2)))
    return positioned_move(ENGINE.kinematics,BIND,points,float(state.speed),state.surface)


def selected(state):
    return (state.first,state.second) if state.both else (state.first,)


def set_points(state, points):
    global BUSY
    BUSY = True
    try:
        state.mode = "TARGETS"
        state.both = len(points)==2
        for index,(key,point) in enumerate(points):
            setattr(state,("first","second")[index],key)
            anchor = probe(key).position(BIND)
            setattr(state,("offset1","offset2")[index],tuple(x-y for x,y in zip(point,anchor)))
    finally:
        BUSY = False


def submit(scene, *, check_only=False):
    global MESSAGE, DIRTY, LAST_SUBMIT, CHECK
    DIRTY = False
    LAST_SUBMIT = monotonic()
    request = plan(scene)
    result = ENGINE.assess(OWNER,request) if check_only else ENGINE.submit(OWNER,request)
    valid = result.status in ("accepted","paused")
    CHECK = "Reachable" + (" · press Move to follow" if check_only else "") if valid else "Rejected"
    MESSAGE = rejection_hint(result.reason)
    return result


def use_verified(scene):
    global ARMED, BUSY
    state = scene.ues1
    if state.mode=="JOINT":
        angle, move = joint_example(ENGINE,scene.ues0.joint,state.axis,float(state.speed))
        check = ENGINE.assess(OWNER,move)
        if check.status not in ("accepted","paused"):
            raise ValueError(rejection_hint(check.reason))
        BUSY = True
        try:
            state.angle = angle
        finally:
            BUSY = False
    else:
        points,_ = recommend(ENGINE,OWNER,selected(state),BIND,float(state.speed),state.surface)
        set_points(state,points)
    ARMED = True
    return submit(scene)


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
    global PREVIOUS, MESSAGE, DIRTY, CHECK
    scene = bpy.context.scene
    if DIRTY and now-LAST_SUBMIT >= .12:
        try:
            submit(scene,check_only=not ARMED)
        except (ValueError,PermissionError) as exc:
            MESSAGE = rejection_hint(str(exc))
            CHECK = "Rejected"
            DIRTY = False
    dt = max(0.,min(now-PREVIOUS,.05))
    if running_demo() and scene.ues1.slow:
        dt /= 3
    result = ENGINE.tick(dt)
    PREVIOUS = now
    if DISPLAYED!=ENGINE.state.revision:
        apply_pose()
    if running_demo():
        previous = RUN.points
        RUN.advance(result,dt)
        if RUN.points and RUN.points!=previous:
            set_points(scene.ues1,RUN.points)
        if RUN.status=="failed":
            MESSAGE = RUN.message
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
    global ENABLED, PREVIOUS, DRAW_HANDLE
    if active_base():
        raise ValueError("Exit UES-0 preview before starting UES-1")
    BASE["activate"](context)
    ENABLED = True
    ENGINE.reset(OWNER)
    apply_pose()
    PREVIOUS = monotonic()
    if DRAW_HANDLE is None:
        DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(draw_bounds,(),"WINDOW","POST_VIEW")
    if not bpy.app.timers.is_registered(timer):
        bpy.app.timers.register(timer,first_interval=.03)


def leave(context):
    global ENABLED, ENGINE, ARMED, DIRTY, MESSAGE, DRAW_HANDLE, RUN, CHECK
    ENABLED = ARMED = DIRTY = False
    DEMO.clear()
    if bpy.app.timers.is_registered(timer):
        bpy.app.timers.unregister(timer)
    if DRAW_HANDLE is not None:
        bpy.types.SpaceView3D.draw_handler_remove(DRAW_HANDLE,"WINDOW")
        DRAW_HANDLE = None
    BASE["deactivate"](context)
    ENGINE = ContinuousMotor(BASE["BODY"])
    MESSAGE = ""
    RUN = None
    CHECK = "Drag a target to check it"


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


def launch_case(context):
    global RUN, ARMED, DIRTY, MESSAGE, CHECK
    scene = context.scene
    state = scene.ues1
    if state.review_case in LOCAL_DEMOS:
        key = scene.ues0.joint if state.mode=="JOINT" else "joint.left_upper_arm"
    else:
        key = state.first
    if key not in ENGINE.kinematics.indices:
        raise ValueError("Select a supported joint for this demonstration.")
    DEMO.clear()
    ARMED = DIRTY = False
    MESSAGE = CHECK = ""
    RUN = DemoRun(ENGINE,OWNER,state.review_case,key)
    frame_for_inspection(context,RUN.viewing_points(),demo_view=True)


def record(scene, verdict, *, case=None):
    state = scene.ues1
    data = read(REPORT) if REPORT.is_file() else {"schema":"mk37.ues1.owner/1",
        "source_master":BASE["BODY"].source_sha256,"observations":[]}
    row = {"verdict":verdict,"note":state.note,
           "mode":state.mode,"target_a":state.first,"target_b":state.second if state.both else None,
           "joint":scene.ues0.joint,"speed":state.speed,"feedback":ENGINE.feedback.to_wire()}
    if case is not None:
        run = RUN if RUN is not None and RUN.case.key==case else None
        row.update(case=case,automated_demo="NOT RUN" if run is None else run.status,
                   automated_events=[] if run is None else run.events,slow_demo=state.slow)
    data["observations"].append(row)
    atomic_json(REPORT,data)
    if case is not None:
        RATINGS[case] = verdict


def advance_review(state, offset):
    keys = tuple(BY_CASE)
    index = keys.index(state.review_case)
    state.review_case = keys[max(0,min(index+offset,len(keys)-1))]


def frame_targets(context):
    positions = (probe(key).position(ENGINE.state.pose.transforms) for key in selected(context.scene.ues1))
    frame_for_inspection(context,positions)


def frame_for_inspection(context, positions, *, demo_view=False):
    points = [Vector(position) for position in positions]
    center = sum(points,Vector()) / len(points)
    radius = max((point-center).length for point in points)
    for area in context.screen.areas:
        if area.type=="VIEW_3D":
            view = area.spaces.active.region_3d
            view.view_location = BASE["rig"]().matrix_world @ center
            view.view_distance = max(.52,3.8*radius) if demo_view else max(.68,4.5*radius)
            if demo_view:
                view.view_perspective = "ORTHO"
                view.view_rotation = Quaternion((0.,0.,1.),radians(13)) @ Quaternion((1.,0.,0.),radians(82))


def plane_vertices(state):
    if RUN is not None and RUN.case.key=="constraint" and RUN.contact is not None:
        plane = RUN.barrier if RUN.phase=="blocked" else RUN.contact
        normal = Vector(plane.normal)
        center = Vector(RUN.points[0][1])
        center += normal*(plane.offset_m-normal.dot(center))
    elif state.surface in ("CLEAR","CONTACT"):
        center = Vector(probe(state.first).position(BIND))
        center.z -= .015
        normal = Vector((0.,0.,1.))
    else:
        return ()
    a = normal.orthogonal().normalized()*.075
    b = normal.cross(a)
    corners = (center-a-b,center+a-b,center+a+b,center-a+b)
    return tuple(p for index,corner in enumerate(corners) for p in (corner,corners[(index+1)%4]))


def draw_bounds():
    global BOUNDS_DRAWN
    if not active():
        return
    state = bpy.context.scene.ues1
    if state.mode!="TARGETS" or not state.boundaries:
        return
    if RUN is not None and RUN.case.key in LOCAL_DEMOS:
        return
    rig_space = BASE["rig"]().matrix_world
    keys = selected(state)
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    depth = gpu.state.depth_test_get()
    blend = gpu.state.blend_get()
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        shader.bind()
        for key,color in zip(keys,RING_COLORS):
            center,radius = diagnostic_envelope(ENGINE.kinematics,ENGINE.state,key,keys)
            vertices = []
            for a,b in ((0,1),(0,2),(1,2)):
                ring = []
                for i in range(32):
                    p = list(center)
                    p[a] += radius*cos(i*tau/32)
                    p[b] += radius*sin(i*tau/32)
                    ring.append(rig_space @ Vector(p))
                vertices.extend(x for i,p in enumerate(ring) for x in (p,ring[(i+1)%32]))
            shader.uniform_float("color",(*color,.38))
            batch_for_shader(shader,"LINES",{"pos":vertices}).draw(shader)
        plane = plane_vertices(state)
        if plane:
            shader.uniform_float("color",(.45,.95,.50,.65))
            batch_for_shader(shader,"LINES",{"pos":[rig_space @ v for v in plane]}).draw(shader)
        BOUNDS_DRAWN += 1
    finally:
        gpu.state.depth_test_set(depth)
        gpu.state.blend_set(blend)


class LabCommand(bpy.types.Operator):
    bl_idname = "ues1.control"
    bl_label = "UES-1 movement control"
    action: StringProperty()

    @classmethod
    def poll(cls,context):
        return session()

    def execute(self,context):
        global ARMED, DIRTY, MESSAGE, RUN, CHECK
        scene = context.scene
        try:
            if self.action=="enter":
                enter(context)
            elif not active():
                return {"CANCELLED"}
            elif self.action=="exit":
                leave(context)
            elif self.action=="cancel_demo":
                if running_demo():
                    RUN.status = "stopped"
                    RUN.message = "Demo stopped"
                ENGINE.cancel(OWNER)
            elif running_demo():
                raise ValueError("Wait for the demonstration or choose Stop Demo.")
            elif self.action=="move":
                RUN = None
                DEMO.clear()
                ARMED = True
                submit(scene)
            elif self.action=="verified":
                RUN = None
                DEMO.clear()
                use_verified(scene)
            elif self.action=="demo":
                RUN = None
                demo(scene)
            elif self.action=="case":
                launch_case(context)
            elif self.action in ("previous","next"):
                advance_review(scene.ues1,-1 if self.action=="previous" else 1)
            elif self.action in ("PASS","FAIL"):
                state = scene.ues1
                record(scene,self.action,case=state.review_case)
                MESSAGE = f"Saved {self.action} for {BY_CASE[state.review_case].label}"
                state.note = ""
                if state.guided:
                    advance_review(state,1)
            elif self.action in ("pause","cancel"):
                DEMO.clear()
                ARMED = DIRTY = False
                (ENGINE.pause if self.action=="pause" else ENGINE.cancel)(OWNER)
            elif self.action=="resume":
                result = ENGINE.resume(OWNER)
                ARMED = result.status=="accepted"
            elif self.action=="reset":
                RUN = None
                ENGINE.reset(OWNER)
                ARMED = DIRTY = False
                DEMO.clear()
                MESSAGE = ""
                CHECK = "Drag a target to check it"
                apply_pose()
            elif self.action=="focus":
                key = scene.ues0.joint
                if key in BASE["BODY"].segments:
                    BASE["focus"](context,key)
            elif self.action=="frame":
                frame_targets(context)
            elif self.action=="record":
                record(scene,scene.ues1.verdict)
                self.report({"INFO"},f"Saved {REPORT.name}")
            else:
                return {"CANCELLED"}
        except (ValueError,PermissionError,KeyError) as error:
            MESSAGE = rejection_hint(str(error))
            if self.action in ("move","verified"):
                CHECK = "Rejected"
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
        return (active() and context.scene.ues1.mode=="TARGETS"
                and (RUN is None or RUN.case.key not in LOCAL_DEMOS))

    def setup(self,context):
        self.handles = []
        for prop,color in zip(("offset1","offset2"),RING_COLORS):
            handle = self.gizmos.new("GIZMO_GT_move_3d")
            handle.properties.draw_style = "RING_2D"
            handle.properties.draw_options = {"ALIGN_VIEW","FILL_SELECT"}
            handle.scale_basis = .16
            handle.line_width = 3.
            handle.color,handle.alpha = color,.85
            handle.color_highlight,handle.alpha_highlight = (1.,1.,1.),1.
            handle.use_draw_modal = True
            handle.target_set_prop("offset",context.scene.ues1,prop)
            self.handles.append(handle)

    def draw_prepare(self,context):
        state = context.scene.ues1
        rig = BASE["rig"]()
        for handle,key,color in zip(self.handles,(state.first,state.second),RING_COLORS):
            handle.matrix_space = rig.matrix_world
            handle.matrix_basis = Matrix.Translation(Vector(position(key,(0.,0.,0.))))
            handle.color = (1.,.25,.20) if CHECK=="Rejected" else color
            handle.hide_select = running_demo()
        self.handles[1].hide = not state.both


def button(layout,label,action):
    layout.operator(LabCommand.bl_idname,text=label).action = action


def message_lines(layout, message, width):
    for line in wrap(message, max(22,int(width / 8))):
        layout.label(text=line)


def draw_review(layout,state,width):
    layout.prop(state,"show_review")
    if not state.show_review:
        return
    group = layout.box()
    group.prop(state,"guided")
    group.prop(state,"slow")
    selector = group.column()
    selector.enabled = not running_demo()
    case = BY_CASE[state.review_case]
    if state.guided:
        index = tuple(BY_CASE).index(case.key)
        group.label(text=f"Step {index+1} of {len(CASES)} · {RATINGS.get(case.key,'NOT TESTED')}")
        selector.prop(state,"review_case",text="")
        row = selector.row(align=True)
        button(row,"Previous","previous")
        button(row,"Next","next")
    else:
        selector.prop(state,"review_case")
    if running_demo():
        button(group,"Stop Demo","cancel_demo")
    else:
        button(group,"Run This Demo","case")
    if RUN is not None and RUN.case.key==case.key:
        message_lines(group,RUN.message,width)
    group.prop(state,"note")
    verdict = group.row(align=True)
    verdict.enabled = not running_demo()
    button(verdict,"PASS","PASS")
    button(verdict,"FAIL","FAIL")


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
        layout.label(text="Diagnostic range · ±6° per local axis")
        button(layout,"Exit to legacy","exit")
        feedback = ENGINE.feedback
        progress = f"{feedback.progress:.0%}"
        layout.label(text=f"{feedback.status.title()} · {progress}")
        if CHECK:
            layout.label(text=CHECK)
        if MESSAGE:
            message_lines(layout,MESSAGE,context.region.width)
        draw_review(layout,state,context.region.width)
        manual = layout.column()
        manual.enabled = not running_demo()
        manual.row(align=True).prop(state,"mode",expand=True)
        if state.mode=="TARGETS":
            manual.prop(state,"first")
            manual.prop(state,"both")
            if state.both:
                manual.prop(state,"second")
        else:
            manual.prop(inspect,"region")
            manual.prop(inspect,"joint")
            if inspect.joint in ENGINE.kinematics.indices:
                manual.prop(state,"axis",expand=True)
                manual.prop(state,"angle",slider=True)
            else:
                manual.label(text="Inspection only")
            button(manual,"Focus joint","focus")
        button(manual,"Use Verified Target","verified")
        if state.mode=="TARGETS":
            button(manual,"Frame Targets","frame")
            manual.prop(state,"boundaries")
            manual.prop(state,"advanced")
            if state.advanced:
                manual.prop(state,"offset1")
                if state.both:
                    manual.prop(state,"offset2")
                manual.prop(state,"surface")
        manual.prop(state,"speed",slider=True)
        row = manual.row(align=True)
        button(row,"Move / Update","move")
        button(row,"Auto demo","demo")
        row = manual.row(align=True)
        button(row,"Pause","pause")
        button(row,"Resume","resume")
        button(row,"Cancel","cancel")
        button(manual,"Reset at rest","reset")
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
        guide=lambda: RUN, ratings=RATINGS, reachability=lambda: CHECK,
        bounds_enabled=lambda: DRAW_HANDLE is not None, bounds_drawn=lambda: BOUNDS_DRAWN,
    )


if __name__=="__main__":
    main()
