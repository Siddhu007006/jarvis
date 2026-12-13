"""Installable Blender sidebar for the Black Prince BP8 diagnostic assets."""
bl_info = {
    "name":"Black Prince Movement Lab","author":"BP8","version":(1,0,0),
    "blender":(5,3,0),"location":"3D View > Sidebar > Black Prince",
    "description":"Evaluate the supplied BP8 diagnostic copy and record owner observations",
    "category":"Animation",
}

import json
import time
from pathlib import Path

import bpy
from mathutils import Vector
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty

from .motion import DIGITS, JOINT_LABELS, LIMITS, SIDES, get_motion

_CACHE={}
_RUNTIME={}
_MOTION={}
_ENUM={}
SECTIONS=(
    ("arm","Shoulder and clavicle",("elev","pro","abd","flex","horiz","roll")),
    ("forearm","Elbow and forearm",("elbow","twist")),
    ("hand","Wrist and palm",("wrist","dev","cup","curl","opp")),
    *((d,d.title(),tuple(d+str(n) for n in (1,2,3))+(d+"_spread",)+(("thumb_roll",) if d=="thumb" else ())) for d in DIGITS),
)
VIEWS={"Front":(0,-1,0),"Side":(1,0,0),"Rear":(0,1,0),"Three-quarter":(.70,-1,.15),"Hand close-up":(.58,-1,.32)}


def root(scene):
    local=Path(bpy.data.filepath).parent
    if (local/"clips.json").is_file():
        return local
    return Path(scene.get("bp8_suite_root",""))


def manifest(scene):
    directory=root(scene)
    key=str(directory)
    if key not in _CACHE:
        _CACHE[key]=json.loads((directory/"clips.json").read_text(encoding="utf-8"))
    return _CACHE[key]


def usable(scene):
    if not scene or not scene.get("bp8_diagnostic"):
        return False
    try:
        m=manifest(scene)
        legal={m["master"],*(s["file"] for s in m["sections"])}
        return Path(bpy.data.filepath).name in legal
    except (OSError,ValueError,KeyError):
        return False


def active(state,scene):
    return next((c for c in manifest(scene)["catalog"] if c["id"]==state.clip),None)


def case_items(self,context):
    if context is None or not usable(context.scene):
        return [("none","Open the BP8 diagnostic file","")]
    k=(str(root(context.scene)),self.category,self.side)
    if k not in _ENUM:
        items=[(c["id"],c["title"]+(f" [{c['side']}]" if self.side=="B" and c["side"]!="B" else ""),
                f"Frames {c['start']}–{c['end']}") for c in manifest(context.scene)["catalog"]
               if c["category"]==self.category and (self.side=="B" or c["side"] in (self.side,"B"))]
        _ENUM[k]=items
    return _ENUM[k] or [("none","No unilateral recipe in this category","")]


def _select_first(state,context):
    if context and usable(context.scene):
        entries=case_items(state,context)
        if not any(item[0]==state.clip for item in entries):
            state.clip=entries[0][0]


def motion(context):
    token=context.scene.as_pointer()
    if token not in _MOTION:
        _MOTION.clear()
        _MOTION[token]=get_motion()
    return _MOTION[token]


def detach(context):
    m=motion(context)
    m.rig.animation_data.action=None
    m.body.data.shape_keys.animation_data.action=None
    for ob in context.scene.objects:
        if ob.type=="MESH" and ob.name.startswith("BP8 "):
            ob.hide_set(True)
    return m


def joint_values(state):
    result={}
    for side in SIDES:
        result[side]={k:getattr(state,f"{side}_{k}") for k in LIMITS}
        result[side]["distributed"]=state.distribute
    return result


def update_joints(self,context):
    if not context or not usable(context.scene) or not self.manual or self.batch:
        return
    detach(context).apply(joint_values(self))


def bind_clip(context,case,snap=True):
    scene=context.scene
    state=scene.bp8_state
    state.manual=False
    m=motion(context)
    m.rig.animation_data.action=bpy.data.actions[scene["bp8_master_action"]]
    m.body.data.shape_keys.animation_data.action=bpy.data.actions[scene["bp8_shape_action"]]
    for ob in scene.objects:
        if ob.type=="MESH" and ob.name.startswith("BP8 "):
            ob.hide_set(False)
    scene.use_preview_range=True
    # A chapter file can still select another clip through the lab.
    scene.frame_start=min(scene.frame_start,case["start"])
    scene.frame_end=max(scene.frame_end,case["end"])
    scene.frame_preview_start=case["start"]
    scene.frame_preview_end=case["end"]
    if snap:
        scene.frame_set(case["start"])


def tick():
    scene=bpy.context.scene
    key=scene.as_pointer()
    run=_RUNTIME.get(key)
    if run is None or not usable(scene):
        return None
    state=scene.bp8_state
    case=active(state,scene)
    if case is None or state.manual:
        _RUNTIME.pop(key,None)
        return None
    now=time.monotonic()
    steps=int((now-run)*manifest(scene)["fps"]*float(state.speed))
    if not steps:
        return .008
    _RUNTIME[key]=run+steps/(manifest(scene)["fps"]*float(state.speed))
    frame=scene.frame_current+steps
    if frame>case["end"]:
        if state.loop:
            frame=case["start"]+(frame-case["start"])%(case["end"]-case["start"]+1)
        else:
            scene.frame_set(case["end"])
            _RUNTIME.pop(key,None)
            return None
    scene.frame_set(frame)
    return .008


def report_path(scene):
    return root(scene)/"manual_verification.json"


def combined_row(automated,manual):
    observed=manual.get("verdict","NOT TESTED")
    return {"id":automated["id"],"movement":automated["title"],"side":automated["side"],
            "automated":automated["verdict"],"owner":observed,"qualified":automated["verdict"]=="PASS" and observed=="PASS",
            "witness_frame":automated["witness_frame"],"witness_joint":automated["witness_joint"],
            "automated_reason":automated["reason"],"owner_observation":manual.get("observation","")}



def existing(scene):
    path=report_path(scene)
    if not path.exists():
        return {"origin":"Owner visual verification","source_sha256":manifest(scene)["source_sha256"],"results":{}}
    return json.loads(path.read_text(encoding="utf-8"))


def write_verdict(scene,case,state):
    data=existing(scene)
    data["results"][case["id"]]={"verdict":state.verdict,"observation":state.note,
                                  "observed_frame":scene.frame_current,"mode":"manual" if state.manual else "preset",
                                  "joint_degrees":joint_values(state) if state.manual else None}
    target=report_path(scene)
    staging=target.with_suffix(".json.tmp")
    staging.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding="utf-8")
    staging.replace(target)
    automated=root(scene)/"automated_qualification.json"
    if target.name=="manual_verification.json" and automated.is_file():
        tests=json.loads(automated.read_text(encoding="utf-8"))["cases"]
        target=root(scene)/"readiness_matrix.json"
        previous={item["id"]:item for item in json.loads(target.read_text(encoding="utf-8"))} if target.is_file() else {}
        readiness=[{**previous.get(item["id"],{}),**combined_row(item,data["results"].get(item["id"],{}))} for item in tests]
        staging=target.with_suffix(".json.tmp")
        staging.write_text(json.dumps(readiness,indent=2,ensure_ascii=False),encoding="utf-8")
        staging.replace(target)


def camera_view(context,label):
    scene=context.scene
    state=scene.bp8_state
    area=context.area
    if area is None or area.type!="VIEW_3D":
        area=next((a for a in context.screen.areas if a.type=="VIEW_3D"),None)
    if area is None:
        return False
    space=area.spaces.active
    rv=space.region_3d
    target=Vector((0,0,1.31))
    direction=Vector(VIEWS[label])
    distance=1.84
    if label=="Hand close-up":
        side=state.hand_camera
        m=motion(context)
        hand=m.bones[f"hand_{side}"]
        finger=m.bones[f"middle1_{side}"]
        target=m.rig.matrix_world @ hand.head.lerp(finger.tail,.68)
        # Look into the palm at the current pose, avoiding edge-on views.
        palmar=hand.matrix.to_quaternion()@Vector((0,0,-1))
        direction=palmar+Vector((.30 if side=="L" else -.30,-.26,.12))
        distance=.32
    elif label=="Side" and state.side=="R":
        direction.x=-1
    rv.view_location=target
    rv.view_rotation=(-direction).to_track_quat("-Z","Y")
    rv.view_distance=distance
    rv.view_perspective="ORTHO"
    area.tag_redraw()
    return True


class BP8_State(bpy.types.PropertyGroup):
    side: EnumProperty(name="Testing side",items=[("L","Left",""),("R","Right",""),("B","Bilateral","")],
                       default="B",update=_select_first)
    category: EnumProperty(name="Category",items=[
        ("shoulders","Shoulder and upper arm",""),("forearms","Elbow and forearm",""),("wrists","Wrist",""),
        ("left_fingers","Left finger articulation",""),("right_fingers","Right finger articulation",""),
        ("gestures","Functional hand gestures",""),("bilateral","Coordinated bilateral",""),("stress","Mixed stress","")],
        update=_select_first)
    clip: EnumProperty(name="Movement",items=case_items)
    speed: EnumProperty(name="Playback speed",items=[(".25","0.25×",""),(".5","0.5×",""),
                        ("1","1×",""),("2","2×","")],default="1")
    loop: BoolProperty(name="Loop",default=True)
    manual: BoolProperty(default=False)
    batch: BoolProperty(default=False,options={"SKIP_SAVE"})
    distribute: BoolProperty(name="Test proportional forearm twist helper",default=False,update=update_joints)
    joint_section: EnumProperty(name="Region",items=[(key,label,"") for key,label,_ in SECTIONS])
    hand_camera: EnumProperty(name="Hand camera",items=[("L","Left hand",""),("R","Right hand","")])
    verdict: EnumProperty(name="Owner result",items=[("NOT TESTED","Not tested",""),("PASS","Pass",""),("FAIL","Fail","")])
    note: StringProperty(name="Observation",maxlen=2000)


for _side in SIDES:
    for _key,(_lo,_hi,_zero) in LIMITS.items():
        BP8_State.__annotations__[f"{_side}_{_key}"]=FloatProperty(name=JOINT_LABELS[_key],min=_lo,max=_hi,default=_zero,
                                                                  update=update_joints,precision=1)


class BP8_Command(bpy.types.Operator):
    bl_idname="bp8.command"
    bl_label="Black Prince Movement Lab command"
    command: StringProperty()

    @classmethod
    def poll(cls,context):
        return usable(context.scene)

    def execute(self,context):
        scene=context.scene
        state=scene.bp8_state
        case=active(state,scene)
        action=self.command
        key=scene.as_pointer()
        try:
            if action in {"manual","neutral","pause","stop","load","play","restart"}:
                _RUNTIME.pop(key,None)
            if action=="pause":
                return {"FINISHED"}
            if action in {"manual","neutral"}:
                state.manual=True
                m=detach(context)
                if action=="neutral":
                    state.batch=True
                    for side in SIDES:
                        for k,(_,_,zero) in LIMITS.items():
                            setattr(state,f"{side}_{k}",zero)
                    state.batch=False
                m.apply(joint_values(state))
            elif action.startswith("view:"):
                if not camera_view(context,action[5:]):
                    return {"CANCELLED"}
            elif action.startswith("shade:"):
                area=context.area
                if area is None or area.type!="VIEW_3D":
                    area=next((a for a in context.screen.areas if a.type=="VIEW_3D"),None)
                if area is None:
                    return {"CANCELLED"}
                area.spaces.active.shading.type=action[6:]
            elif not case:
                self.report({"WARNING"},"Select an available movement")
                return {"CANCELLED"}
            elif action in {"load","stop","restart","play","previous","next","peak"}:
                snap=action in {"load","stop","restart"} or not case["start"]<=scene.frame_current<=case["end"]
                bind_clip(context,case,snap=snap)
                if action=="peak":
                    scene.frame_set(case["peak"])
                if action in {"previous","next"}:
                    state.manual=False
                    frame=scene.frame_current+(1 if action=="next" else -1)
                    scene.frame_set(max(case["start"],min(case["end"],frame)))
                if action in {"play","restart"}:
                    if scene.frame_current==case["end"]:
                        scene.frame_set(case["start"])
                    _RUNTIME[key]=time.monotonic()
                    if not bpy.app.timers.is_registered(tick):
                        bpy.app.timers.register(tick,first_interval=.008)
            elif action=="read_verdict":
                record=existing(scene)["results"].get(case["id"],{})
                state.verdict=record.get("verdict","NOT TESTED")
                state.note=record.get("observation","")
            elif action=="save_verdict":
                write_verdict(scene,case,state)
                self.report({"INFO"},"Saved owner verification")
            else:
                return {"CANCELLED"}
        except (RuntimeError,KeyError,ValueError,OSError) as error:
            self.report({"ERROR"},str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def button(layout,label,action):
    layout.operator(BP8_Command.bl_idname,text=label).command=action


class BP8_Panel(bpy.types.Panel):
    bl_label="Black Prince Movement Lab"
    bl_idname="BP8_PT_movement_lab"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Black Prince"

    def draw(self,context):
        layout=self.layout
        scene=context.scene
        if not usable(scene):
            layout.label(text="Open a BP8 diagnostic blend.")
            return
        state=scene.bp8_state
        library=layout.box()
        library.prop(state,"side",expand=True)
        library.prop(state,"category")
        library.prop(state,"clip")
        row=library.row(align=True)
        button(row,"Load","load")
        button(row,"Peak","peak")
        row=library.row(align=True)
        for label,cmd in (("Play","play"),("Pause","pause"),("Stop","stop"),("Restart","restart")):
            button(row,label,cmd)
        row=library.row(align=True)
        button(row,"−1 frame","previous")
        button(row,"+1 frame","next")
        row.prop(state,"loop")
        library.prop(state,"speed")
        library.label(text=f"Frame {scene.frame_current}")
        view=layout.box()
        for names in (("Front","Side","Rear"),("Three-quarter","Hand close-up")):
            row=view.row(align=True)
            for name in names:
                button(row,name,"view:"+name)
        view.prop(state,"hand_camera",expand=True)
        row=view.row(align=True)
        button(row,"Solid","shade:SOLID")
        button(row,"Material","shade:MATERIAL")

        manual=layout.box()
        row=manual.row(align=True)
        button(row,"Joint controls","manual")
        button(row,"Reset neutral","neutral")
        if state.manual:
            manual.prop(state,"joint_section")
            keys=next(values for key,_,values in SECTIONS if key==state.joint_section)
            for s in (SIDES if state.side=="B" else (state.side,)):
                manual.label(text="Left" if s=="L" else "Right")
                for k in keys:
                    manual.prop(state,f"{s}_{k}")
            if state.joint_section=="forearm":
                manual.prop(state,"distribute")
        report=layout.box()
        report.prop(state,"verdict")
        report.prop(state,"note")
        row=report.row(align=True)
        button(row,"Read saved result","read_verdict")
        button(row,"Save owner result","save_verdict")


CLASSES=(BP8_State,BP8_Command,BP8_Panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.bp8_state=PointerProperty(type=BP8_State)


def unregister():
    _RUNTIME.clear()
    _MOTION.clear()
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    del bpy.types.Scene.bp8_state
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

