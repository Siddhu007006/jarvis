"""Extend the existing Black Prince Movement Lab in a disposable Blender session."""
import math
import os
from pathlib import Path
import sys
from uuid import uuid4
from types import SimpleNamespace

import bpy
from bpy.props import EnumProperty, FloatProperty, PointerProperty, StringProperty
from mathutils import Matrix, Quaternion

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent),str(ROOT/"movement_lab")]

from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import Command, JointGoal, Motor, Status
from BlackPrince.ues.publication import atomic_json, read
import black_prince_movement_lab as legacy

SESSION_FILE = Path(bpy.data.filepath).resolve()
REVIEW_ROOT = Path(os.environ["BLACKPRINCE_UES0_OWNER"])
REVIEW_ROOT.mkdir(parents=True,exist_ok=True)
SESSION_ID = uuid4().hex
REVIEW_PATH = REVIEW_ROOT/f"ues0-{SESSION_ID}.json"
AUTHORITY = "ues0.local-movement-lab"
MANIFEST = read(ROOT/"capabilities/ues_body_v1.json")
BODY = load_anatomy()
MOTOR = Motor(BODY)
RESULT = None
SAVED = None
REGIONS = [(key,label,"") for key,label in MANIFEST["regions"].items()]
JOINTS = {region:[(key,key,segment.bone) for key,segment in BODY.segments.items() if segment.region==region]
          for region in MANIFEST["regions"]}


def session():
    return Path(bpy.data.filepath).resolve()==SESSION_FILE


def choices(state,context):
    return JOINTS[state.region] or [("__none__","No saved segment","")]


def select_first(state,context):
    if JOINTS[state.region]:
        state.joint = JOINTS[state.region][0][0]


class ReviewState(bpy.types.PropertyGroup):
    region: EnumProperty(name="Body region",items=REGIONS,default="neck_head",update=select_first)
    joint: EnumProperty(name="Canonical segment",items=choices)
    axis: EnumProperty(name="Local axis",items=[(x,x,"") for x in "XYZ"],default="X")
    degrees: FloatProperty(name="Preview angle",subtype="NONE",min=-12.,max=12.,precision=2)
    verdict: EnumProperty(name="Owner verdict",items=[("NOT TESTED","Not tested",""),("PASS","Pass",""),("FAIL","Fail","")])
    note: StringProperty(name="Observation",maxlen=512)


def animation_owners(scene):
    for obj in scene.objects:
        yield obj
        if obj.type=="MESH" and obj.data.shape_keys:
            yield obj.data.shape_keys


def rig():
    return bpy.data.objects[MANIFEST["source"]["armature"]]


def apply_pose():
    by_name = rig().pose.bones
    state = MOTOR.state
    for key in BODY.preview:
        bone = by_name[BODY.segments[key].bone]
        x,y,z,w = state.joints[key].orientation_xyzw
        bone.rotation_quaternion = Quaternion((w,x,y,z))
    bpy.context.view_layer.update()


def activate(context):
    global SAVED,RESULT
    if SAVED is not None:
        return
    scene = context.scene
    if context.screen and context.screen.is_animation_playing:
        bpy.ops.screen.animation_cancel(restore_frame=False)
    legacy._RUNTIME.pop(scene.as_pointer(),None)
    legacy._MOTION.pop(scene.as_pointer(),None)
    scene.bp8_state.manual = False
    animation = [(owner.animation_data,owner.animation_data.action,owner.animation_data.action_slot)
                 for owner in animation_owners(scene) if owner.animation_data and owner.animation_data.action]
    bones = [(b,b.rotation_mode,b.matrix_basis.copy()) for b in rig().pose.bones]
    shapes = [(key,key.value) for ob in scene.objects if ob.type=="MESH" and ob.data.shape_keys
              for key in ob.data.shape_keys.key_blocks if key.name!="Basis"]
    SAVED = (scene,scene.frame_current,animation,bones,shapes)
    for ad,_,_ in animation:
        ad.action = None
    for bone,_,_ in bones:
        bone.rotation_mode = "QUATERNION"
        bone.matrix_basis = Matrix.Identity(4)
    for key,_ in shapes:
        key.value = 0.
    MOTOR.reset()
    RESULT = None
    apply_pose()


def deactivate(context):
    global SAVED,RESULT
    if SAVED is None:
        return
    scene,frame,animation,bones,shapes = SAVED
    for bone,mode,basis in bones:
        bone.rotation_mode = mode
        bone.matrix_basis = basis
    for key,value in shapes:
        key.value = value
    for ad,action,slot in animation:
        ad.action = action
        ad.action_slot = slot
    scene.frame_set(frame)
    context.view_layer.update()
    SAVED = RESULT = None
    MOTOR.reset()


def focus(context,key):
    position = rig().pose.bones[BODY.segments[key].bone].head
    for area in context.screen.areas if context.screen else ():
        if area.type=="VIEW_3D":
            view = area.spaces.active.region_3d
            view.view_location = rig().matrix_world @ position
            view.view_distance = .68 if BODY.segments[key].region in {"face","hand","foot"} else 1.45
            area.tag_redraw()


class ReviewCommand(bpy.types.Operator):
    bl_idname = "ues0.preview"
    bl_label = "UES-0 Movement Lab"
    operation: StringProperty()

    @classmethod
    def poll(cls,context):
        return session()

    def execute(self,context):
        global RESULT
        state = context.scene.ues0
        selected = state.joint
        try:
            if self.operation=="enter":
                activate(context)
            elif self.operation=="leave":
                deactivate(context)
            elif self.operation=="focus" and selected in BODY.segments:
                focus(context,selected)
            elif self.operation=="record" and selected in BODY.segments:
                data = read(REVIEW_PATH) if REVIEW_PATH.is_file() else {
                    "schema":"mk37.ues.owner_review/1","source_master":BODY.source_sha256,"results":{}}
                data["results"][selected] = {"verdict":state.verdict,"observation":state.note,
                                             "motor_revision":MOTOR.state.revision,"angle_deg":state.degrees,
                                             "axis":state.axis}
                atomic_json(REVIEW_PATH,data)
                self.report({"INFO"},f"Owner review saved in {REVIEW_PATH.name}")
            elif SAVED is not None and self.operation=="reset":
                state.degrees = 0.
                MOTOR.reset()
                apply_pose()
                RESULT = None
            elif SAVED is not None and self.operation=="apply":
                if selected not in BODY.preview:
                    raise ValueError("This segment is inspection only")
                half = math.radians(state.degrees)/2
                q = tuple(math.sin(half) if axis==state.axis else 0. for axis in "XYZ")+(math.cos(half),)
                request = Command(uuid4().hex,(JointGoal(selected,q),))
                MOTOR.submit(AUTHORITY,request)
                MOTOR.begin(AUTHORITY,request.command_id)
                RESULT = MOTOR.finish(AUTHORITY,request.command_id)
                if RESULT.status in (Status.REACHED,Status.LIMITED):
                    apply_pose()
            else:
                return {"CANCELLED"}
        except (ValueError,PermissionError,KeyError) as error:
            self.report({"ERROR"},str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def button(layout,label,op):
    layout.operator(ReviewCommand.bl_idname,text=label).operation=op


class ReviewPanel(bpy.types.Panel):
    bl_label = "UES-0 Whole-body Inspection"
    bl_idname = "UES0_PT_review"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Black Prince"

    @classmethod
    def poll(cls,context):
        return session()

    def draw(self,context):
        layout = self.layout
        state = context.scene.ues0
        layout.label(text="Disposable preview • published assets protected")
        button(layout,"Exit UES preview" if SAVED else "Enable UES preview","leave" if SAVED else "enter")
        layout.prop(state,"region")
        layout.prop(state,"joint")
        key = state.joint
        if key not in BODY.segments:
            return
        seg,record = BODY.segments[key],BODY.records[key]
        layout.label(text=seg.bone)
        layout.label(text=record["kind"].replace("_"," ").title())
        layout.label(text=f"Length {seg.length_m*1000:.1f} mm • not anatomically qualified")
        button(layout,"Focus selected segment","focus")
        if SAVED:
            pose = MOTOR.state.pose.transforms[key]
            layout.label(text=f"Revision {MOTOR.state.revision} · rig coordinates")
            layout.label(text="XYZ m "+", ".join(f"{x:.3f}" for x in pose.position_m))
            q = MOTOR.state.joints[key].orientation_xyzw
            layout.label(text="Local xyzw "+", ".join(f"{x:.3f}" for x in q))
            if key in BODY.preview:
                layout.prop(state,"axis",expand=True)
                layout.prop(state,"degrees")
                button(layout,"Apply local rotation","apply")
            else:
                layout.label(text="Inspection only")
            if RESULT:
                layout.label(text=f"Last command: {RESULT.status.value}")
            button(layout,"Reset to bind pose","reset")
        layout.prop(state,"verdict")
        layout.prop(state,"note")
        button(layout,"Save owner observation","record")


legacy_draw = legacy.BP8_Panel.draw


def exclusive_legacy_draw(panel,context):
    if SAVED is not None:
        panel.layout.label(text="Exit UES preview to use BP8 and R6 controls.")
    else:
        legacy_draw(panel,context)


def legacy_available(cls,context):
    return session() and SAVED is None


def setup():
    binding = legacy.binding(bpy.context.scene)
    if binding["master"]!=BODY.source_sha256:
        raise RuntimeError("Preview rig and anatomy publication disagree")
    if not isinstance(binding["lab"],str):
        raise RuntimeError("Missing pinned Lab asset")
    # Keep the old verdict writer in a per-session output folder. The
    # published diagnostic metadata remains available from the scratch copy.
    output = REVIEW_ROOT/f"legacy-{SESSION_ID}"
    output.mkdir()
    automated = SESSION_FILE.parent/"verification/owner/automated_qualification.json"
    if automated.is_file():
        (output/"automated_qualification.json").write_bytes(automated.read_bytes())
    legacy.verification_root = lambda scene:output
    legacy.BP8_Panel.draw = exclusive_legacy_draw
    legacy.BP8_Command.poll = classmethod(legacy_available)
    legacy.register()
    legacy._select_first(bpy.context.scene.bp8_state,bpy.context)
    for cls in (ReviewState,ReviewCommand,ReviewPanel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues0 = PointerProperty(type=ReviewState)
    select_first(bpy.context.scene.ues0,bpy.context)


def sidebar():
    global ATTEMPTS
    ATTEMPTS += 1
    pending = False
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type!="VIEW_3D":
                continue
            if not area.spaces.active.show_region_ui:
                area.spaces.active.show_region_ui = True
                area.tag_redraw()
                pending = True
                continue
            region = next((r for r in area.regions if r.type=="UI"),None)
            if region is None or region.width<=1:
                pending = True
                continue
            if region.active_panel_category!="Black Prince":
                try:
                    with bpy.context.temp_override(window=window,area=area,region=region):
                        region.active_panel_category = "Black Prince"
                except (AttributeError,TypeError):
                    pending = True
                area.tag_redraw()
    return .25 if pending and ATTEMPTS<32 else None


ATTEMPTS = 0
if __name__=="__main__":
    # Expose the exact executed instance to the optional native smoke script.
    sys.modules["ues0_live_preview"] = SimpleNamespace(active=lambda: SAVED is not None,
        body=BODY,motor=MOTOR,review_path=REVIEW_PATH,session_file=SESSION_FILE)
    setup()
    if not bpy.app.background:
        bpy.app.timers.register(sidebar,first_interval=.25)

