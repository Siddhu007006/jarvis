"""M1.1 controls and isolated owner review in the existing diagnostic scene."""
import json
from dataclasses import asdict

import bpy
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty, StringProperty
from mathutils import Vector

from .generalized import Controller
from .motor_contract import Command
from .scenarios import command_for, grip_command, presets

CASES = presets()
ENUM_CASES = [("manual","Manual joint or wrist request","")]+[(key,v[0],"") for key,v in CASES.items()]
OBJECT = "M1.1 Diagnostic object"
ENGINE = {}
FEEDBACK = {}


def hide_fixture():
    obj = bpy.data.objects.get(OBJECT)
    if obj:
        obj.hide_set(True)


def fixture(request):
    hide_fixture()
    if not request.grips:
        return
    target = next(iter(request.grips.values()))
    existing = bpy.data.objects.get(OBJECT)
    if not existing or existing.get("primitive")!=target.shape:
        if existing:
            mesh = existing.data
            bpy.data.objects.remove(existing,do_unlink=True)
            if not mesh.users:
                bpy.data.meshes.remove(mesh)
        if target.shape=="sphere":
            bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=1)
        else:
            bpy.ops.mesh.primitive_cylinder_add(vertices=32,radius=1,depth=2)
        existing = bpy.context.object
        existing.name=OBJECT
        existing["primitive"]=target.shape
        existing.color=(.23,.64,.86,1)
    existing.location=target.center
    existing.scale=(target.radius,target.radius,
                    target.radius if target.shape=="sphere" else target.half_length)
    existing.rotation_mode="QUATERNION"
    existing.rotation_quaternion=Vector(target.axis).to_track_quat("Z","Y")
    existing.hide_set(False)


def controller(context):
    from . import motion
    token=context.scene.as_pointer()
    if token not in ENGINE:
        ENGINE.clear()
        ENGINE[token]=Controller(motion(context))
    return ENGINE[token]


def reset(context):
    ENGINE.clear()
    FEEDBACK.pop(context.scene.as_pointer(),None)
    key = bpy.data.objects["body"].data.shape_keys.key_blocks.get("M1_1_Armhole_Residual")
    if key:
        key.value=0.
    hide_fixture()


def apply(context, request, show_object=False, case="manual"):
    ctrl = controller(context)
    result = ctrl.execute(request)
    FEEDBACK[context.scene.as_pointer()] = {"feedback":result,"request":asdict(request),"case":case}
    if show_object:
        fixture(request)
    return result


def verification_root(context):
    from . import verification_root as locate
    return locate(context.scene)


def report_path(context):
    return verification_root(context)/"manual_m1_1.json"


def read_report(context):
    path=report_path(context)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"results":{}}


def selected_case(state,context):
    if context and bpy.data.filepath:
        try:
            data=read_report(context)["results"].get(state.case,{})
        except (ValueError,OSError):
            data={}
        state.verdict=data.get("verdict","NOT TESTED")
        state.note=data.get("observation","")


class M1_State(bpy.types.PropertyGroup):
    case: EnumProperty(name="Scenario",items=ENUM_CASES,update=selected_case)
    hand: EnumProperty(name="Hand",items=[("L","Left",""),("R","Right","")])
    target: FloatVectorProperty(name="Wrist target (m)",size=3,default=(.37,-.24,1.27),precision=3,min=-3,max=3)
    shape: EnumProperty(name="Object",items=[("sphere","Sphere",""),("cylinder","Cylinder","")])
    radius: FloatProperty(name="Radius (mm)",default=25,min=12,max=65)
    verdict: EnumProperty(name="Owner result",items=[("NOT TESTED","Not tested",""),("PASS","Pass",""),("FAIL","Fail","")])
    note: StringProperty(name="Observation",maxlen=2000)


class M1_Command(bpy.types.Operator):
    bl_idname="bp8.motor_request"
    bl_label="Run or record a Black Prince upper-limb test"
    operation: StringProperty()

    @classmethod
    def poll(cls,context):
        from . import usable
        return context.scene is not None and usable(context.scene)

    def execute(self,context):
        from . import binding, detach, joint_values, _RUNTIME
        scene = context.scene
        state = scene.m1_state
        try:
            if self.operation=="save":
                observed = FEEDBACK.get(scene.as_pointer())
                if not observed or observed["case"]!=state.case:
                    raise ValueError("Run this scenario before recording a verdict")
                report = read_report(context)
                actual = binding(scene)
                if any(report.get(k, actual[k])!=actual[k] for k in ("master","lab")):
                    raise ValueError("Report belongs to another candidate")
                report.update(master=actual["master"],lab=actual["lab"])
                report["results"][state.case]={"verdict":state.verdict,"observation":state.note,
                                              "frame":scene.frame_current,**observed}
                path=report_path(context)
                tmp=path.with_suffix(".tmp")
                tmp.write_text(json.dumps(report,indent=2),encoding="utf-8")
                tmp.replace(path)
                matrix=path.with_name("m1_1_readiness.json")
                if matrix.is_file():
                    rows=json.loads(matrix.read_text(encoding="utf-8"))
                    if state.case in rows:
                        item=rows[state.case]
                        item["owner"]=state.verdict
                        item["qualified"]=item["automated"]=="PASS" and state.verdict=="PASS"
                        tmp=matrix.with_suffix(".tmp")
                        tmp.write_text(json.dumps(rows,indent=2),encoding="utf-8")
                        tmp.replace(matrix)
                self.report({"INFO"},"Saved candidate owner result")
                return {"FINISHED"}
            _RUNTIME.pop(scene.as_pointer(),None)
            scene.bp8_state.manual=True
            detach(context)
            hide_fixture()
            ctrl = controller(context)
            if self.operation=="preset" and state.case!="manual":
                cmd=command_for(ctrl,state.case)
            elif self.operation=="wrist":
                state.case="manual"
                cmd=Command(joints=joint_values(scene.bp8_state),wrist_targets={state.hand:tuple(state.target)})
            elif self.operation=="grip":
                state.case="manual"
                cmd=grip_command(ctrl,state.hand,state.shape,state.radius*.001)
            else:
                state.case="manual"
                cmd=Command(joints=joint_values(scene.bp8_state))
            feedback=apply(context,cmd,show_object=True,case=state.case)
            bp=scene.bp8_state
            bp.batch=True
            try:
                for side, values in feedback["joint_values"].items():
                    for key,value in values.items():
                        if key!="distributed":
                            setattr(bp,f"{side}_{key}",value)
            finally:
                bp.batch=False
            self.report({"INFO"},feedback["status"].replace("_"," ").title())
        except (RuntimeError,ValueError,OSError,KeyError) as error:
            self.report({"ERROR"},str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def button(layout,label,operation):
    layout.operator(M1_Command.bl_idname,text=label).operation=operation


def draw(layout,context):
    box=layout.box()
    state=context.scene.m1_state
    box.label(text="M1.1  Target, grip and contact")
    box.prop(state,"case")
    button(box,"Run scenario","preset")
    box.prop(state,"hand",expand=True)
    box.prop(state,"target")
    button(box,"Reach wrist target","wrist")
    row=box.row(align=True)
    row.prop(state,"shape")
    row.prop(state,"radius")
    button(box,"Solve object grip","grip")
    observed=FEEDBACK.get(context.scene.as_pointer())
    if observed:
        info=observed["feedback"]
        box.label(text="Result  "+info["status"].replace("_"," ").title())
        box.label(text=f"Direct/accepted path  {info['accepted_fraction']:.0%}")
        for side,err in info["target_errors_mm"].items():
            box.label(text=f"{side} wrist error  {err:.1f} mm")
        for group,depth in info["collisions_mm"].items():
            if depth>.01:
                box.label(text=f"{group}  {depth:.2f} mm")
        for name,value in info["contacts"].items():
            if "gap_mm" in value:
                box.label(text=f"{name} gap  {value['gap_mm']:.2f} mm")
            else:
                gap=max(v["gap_mm"] for v in value.values())
                deep=max(v["inside_mm"] for v in value.values())
                box.label(text=f"Grip pad gap ≤{gap:.1f} mm / depth ≤{deep:.1f} mm")
        if any(info["corrective_mm"].values()):
            box.label(text=f"Live armhole L {info['corrective_mm']['L']:.1f} / R {info['corrective_mm']['R']:.1f} mm")
    box.prop(state,"verdict")
    box.prop(state,"note")
    button(box,"Save M1.1 owner result","save")


def register():
    bpy.utils.register_class(M1_State)
    bpy.utils.register_class(M1_Command)
    bpy.types.Scene.m1_state=bpy.props.PointerProperty(type=M1_State)


def unregister():
    ENGINE.clear()
    FEEDBACK.clear()
    del bpy.types.Scene.m1_state
    bpy.utils.unregister_class(M1_Command)
    bpy.utils.unregister_class(M1_State)
