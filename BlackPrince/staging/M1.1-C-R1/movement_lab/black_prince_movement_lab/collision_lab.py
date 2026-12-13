"""Interactive collision review in the existing Black Prince Movement Lab."""
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, PointerProperty, StringProperty
from mathutils import Vector

from .contact_motion import POSES, SIDES, preset
from .anatomical import AnatomicalController, REGIONS, SurfaceIntent
from .distal import Limb
from .distal_contract import NEUTRAL
from . import distal_lab
from .motor_contract import Command

LIVE = {}
PLAY = {}
OVERLAYS = {}
VIEWS = {"Front":(0,-1,0),"Rear":(0,1,0),"Side":(1,0,0),
         "Three-quarter":(1,-1,.21),"Close-up":(1,-1,.11)}
COLLECTION = "M1.1-C Contact Review"


def redraw(context):
    if context.screen:
        for area in context.screen.areas:
            if area.type=="VIEW_3D":
                area.tag_redraw()


def clear_overlay(scene):
    collection = bpy.data.collections.get(COLLECTION)
    if collection and collection.name in scene.collection.children:
        for obj in list(collection.objects):
            data = obj.data
            bpy.data.objects.remove(obj,do_unlink=True)
            if data is not None and not data.users:
                bpy.data.meshes.remove(data)
        bpy.data.collections.remove(collection)


def viewport_overlays(context, enabled):
    for window in context.window_manager.windows:
        if window.scene!=context.scene:
            continue
        for area in window.screen.areas:
            if area.type!="VIEW_3D":
                continue
            overlay = area.spaces.active.overlay
            key = overlay.as_pointer()
            if enabled:
                OVERLAYS.setdefault(key,(overlay.show_overlays,overlay.show_bones))
                overlay.show_overlays = True
                overlay.show_bones = False
            elif key in OVERLAYS:
                overlay.show_overlays,overlay.show_bones = OVERLAYS.pop(key)
            area.tag_redraw()


def leave(context):
    scene = context.scene
    PLAY.pop(scene.as_pointer(),None)
    data = LIVE.pop(scene.as_pointer(),None)
    if data:
        data[0].distal.disable()
    clear_overlay(scene)
    viewport_overlays(context,False)


def active(context):
    from . import usable
    return (context and usable(context.scene) and context.scene.bp8_state.body_region=="upper_limbs"
            and context.scene.bp8_state.upper_lab_mode=="CONTACT")


def report_file(scene):
    from . import verification_root
    return verification_root(scene)/"anatomical_manual.json"


def load_review(context):
    path = report_file(context.scene)
    state = context.scene.contact_state
    records = json.loads(path.read_text(encoding="utf-8"))["results"] if path.is_file() else {}
    saved = records.get(f"{state.preset}:{state.side}",{})
    state.verdict = saved.get("verdict","NOT TESTED")
    state.note = saved.get("observation","")


def initialize(context):
    from . import detach, _RUNTIME
    scene = context.scene
    key = scene.as_pointer()
    if key in LIVE:
        return LIVE[key][0]
    distal_lab.leave(context)
    distal_lab.source_neutral(context)
    _RUNTIME.pop(key,None)
    context.scene.bp8_state.manual = False
    motion = detach(context)
    motion.body.animation_data.action = None
    motion.raw(motion.rotations({s:{"abd":31.,"elbow":15.} for s in SIDES}),{})
    for side in SIDES:
        Limb(motion,side).pose(NEUTRAL)
    context.view_layer.update()
    controller = AnatomicalController(motion)
    LIVE[key] = (controller,None)
    for side, pose in zip(SIDES,controller.seed):
        setattr(scene.contact_state,f"{side}_target",controller.arms[side].wrist(pose))
    return controller


def overlay(context):
    scene = context.scene
    state = scene.contact_state
    viewport_overlays(context,state.visualize)
    clear_overlay(scene)
    if not state.visualize or scene.as_pointer() not in LIVE:
        return
    ctrl, _ = LIVE[scene.as_pointer()]
    collection = bpy.data.collections.new(COLLECTION)
    scene.collection.children.link(collection)
    for solid in ctrl.solids:
        ring = [tuple(xy)+(z,) for z in (solid.floor,solid.ceiling) for xy in solid.outline]
        n = len(solid.outline)
        edges = [(k, (k+1)%n) for k in range(n)] + [(n+k,n+(k+1)%n) for k in range(n)] + [(k,n+k) for k in range(n)]
        mesh = bpy.data.meshes.new(solid.name)
        mesh.from_pydata(ring,edges,[])
        obj = bpy.data.objects.new(solid.name,mesh)
        collection.objects.link(obj)
        obj.hide_render = True
        obj.hide_select = True
        obj.show_in_front = True
        obj.display_type = "WIRE"
    for side in SIDES:
        obj = bpy.data.objects.new(f"Contact target {side}",None)
        collection.objects.link(obj)
        obj.location = getattr(state,f"{side}_target")
        obj.empty_display_type = "SPHERE"
        obj.empty_display_size = .026
        obj.show_in_front = True
    update_overlay(context)


def update_overlay(context):
    scene = context.scene
    collection = bpy.data.collections.get(COLLECTION)
    if not collection or scene.as_pointer() not in LIVE:
        return
    ctrl, route = LIVE[scene.as_pointer()]
    for side in SIDES:
        obj = collection.objects.get(f"Contact target {side}")
        obj.location = getattr(scene.contact_state,f"{side}_target")
    marker = collection.objects.get("Contact location")
    if marker:
        bpy.data.objects.remove(marker,do_unlink=True)
    if route and (route.contacts or route.hit):
        point = next(iter(route.contacts.values()))[2] if route.contacts else route.hit.point_m
        obj = bpy.data.objects.new("Contact location",None)
        collection.objects.link(obj)
        obj.location = point
        obj.empty_display_type = "CIRCLE"
        obj.empty_display_size = .026
        obj.show_in_front = True


def change_visibility(state,context):
    if active(context):
        initialize(context)
        overlay(context)


def view(context,name):
    col = context.scene.contact_state
    key = context.scene.as_pointer()
    ctrl, route = LIVE.get(key,(None,None))
    center = Vector((0,0,1.162))
    if name=="Close-up" and route:
        center = Vector(next(iter(route.contacts.values()))[2]) if route.contacts else (
            Vector(route.hit.point_m) if route.hit else Vector(getattr(col,f"{'L' if col.side=='B' else col.side}_target")))
    if context.screen:
        for area in context.screen.areas:
            if area.type=="VIEW_3D":
                region = area.spaces.active.region_3d
                region.view_perspective = "ORTHO"
                region.view_rotation = (-Vector(VIEWS[name])).to_track_quat("-Z","Y")
                region.view_location = center
                region.view_distance = .80 if name=="Close-up" else 1.46
                area.tag_redraw()


def run(context, request, contacts, sweep, intents=()):
    ctrl = initialize(context)
    scene = context.scene
    key = scene.as_pointer()
    PLAY.pop(key,None)
    if intents:
        plan = ctrl.plan_intents(intents,handling=scene.contact_state.handling)
        for side,target in ctrl.last_targets.items():
            setattr(scene.contact_state,f"{side}_target",target.location)
    else:
        ctrl.last_anatomy = {}
        ctrl.last_targets = {}
        plan = ctrl.plan(request,contacts=contacts,handling=scene.contact_state.handling)
    LIVE[key] = (ctrl,plan)
    update_overlay(context)
    if sweep and len(plan.poses)>1:
        PLAY[key] = (scene,monotonic(),None,None)
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick,first_interval=.02)
    else:
        ctrl.follow(plan)
    redraw(context)
    return plan


def tick():
    for key,(scene,start,paused,_) in list(PLAY.items()):
        if paused is not None:
            continue
        if key not in LIVE or bpy.context.scene!=scene or not active(bpy.context):
            PLAY.pop(key,None)
            continue
        ctrl, plan = LIVE[key]
        duration = max(.45,(len(plan.poses)-1)/24)/scene.contact_state.speed
        t = min(1.,(monotonic()-start)/duration)
        ctrl.follow(plan,t)
        redraw(bpy.context)
        if t>=1.:
            PLAY.pop(key,None)
    return 1/30 if PLAY else None


def change_handling(state,context):
    if not active(context) or context.scene.as_pointer() not in LIVE:
        return
    key = context.scene.as_pointer()
    PLAY.pop(key,None)
    ctrl, _ = LIVE[key]
    # A comparison pose can be inside a surface. Restart from the same clean
    # staging pose for comparison and when reinstating collision handling.
    ctrl.display(ctrl.seed)
    LIVE[key] = (ctrl,None)
    update_overlay(context)
    redraw(context)


class ContactState(bpy.types.PropertyGroup):
    side: EnumProperty(name="Arms",items=[("L","Left",""),("R","Right",""),("B","Both","")],
                       default="B",update=lambda self,ctx: load_review(ctx) if active(ctx) else None)
    preset: EnumProperty(name="Movement",items=[(k,REGIONS[k][0] if k in REGIONS else ("Diagnostic: "+v[0] if k.endswith("_probe") else v[0]),"") for k,v in POSES.items()],
                         update=lambda self,ctx: load_review(ctx) if active(ctx) else None)
    offset_height: FloatProperty(name="Height offset (m)",default=0.,min=-.06,max=.06,precision=3)
    offset_angle: FloatProperty(name="Around-body offset (°)",default=0.,min=-30.,max=30.)
    custom_orientation: BoolProperty(name="Manual palm and finger directions",default=False)
    palm_direction: FloatVectorProperty(name="Left palm XYZ",default=(-1.,0.,0.),size=3,min=-1,max=1)
    finger_direction: FloatVectorProperty(name="Left finger XYZ",default=(0.,-1.,-.29),size=3,min=-1,max=1)
    finger_curl: FloatProperty(name="Relaxed finger curve",default=.10,min=0.,max=.35,precision=2)
    custom_elbow: BoolProperty(name="Manual elbow direction",default=False)
    elbow_direction: FloatVectorProperty(name="Left elbow XYZ",default=(1.,.3,-.8),size=3,min=-1,max=1)
    L_target: FloatVectorProperty(name="Left XYZ (m)",size=3,min=-2,max=2,precision=3)
    R_target: FloatVectorProperty(name="Right XYZ (m)",size=3,min=-2,max=2,precision=3)
    handling: BoolProperty(name="Collision handling",default=True,update=change_handling)
    visualize: BoolProperty(name="Collision surfaces and target markers",default=False,update=change_visibility)
    speed: FloatProperty(name="Sweep speed",default=1.,min=.25,max=2.)
    verdict: EnumProperty(name="Owner verdict",items=[(k,k,"") for k in ("NOT TESTED","PASS","FAIL")])
    note: StringProperty(name="Observation")


class ContactCommand(bpy.types.Operator):
    bl_idname = "bp8.contact"
    bl_label = "Black Prince contact review"
    command: StringProperty()

    def execute(self,context):
        if not active(context):
            return {"CANCELLED"}
        scene = context.scene
        state = scene.contact_state
        key = scene.as_pointer()
        cmd = self.command
        sides = SIDES if state.side=="B" else (state.side,)
        if cmd=="reset":
            leave(context)
            distal_lab.source_neutral(context)
        elif cmd.startswith("view:"):
            view(context,cmd[5:])
        elif cmd=="pause":
            if key in PLAY:
                sc,start,paused,sentinel = PLAY[key]
                now = monotonic()
                PLAY[key] = (sc, start+(now-paused) if paused else start, None if paused else now,sentinel)
        elif cmd=="record":
            from . import binding
            path = report_file(scene)
            identity = binding(scene)["lab"]
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"lab":identity,"results":{}}
            if data["lab"]!=identity:
                self.report({"ERROR"},"Owner report references another Blender file.")
                return {"CANCELLED"}
            route = LIVE.get(key,(None,None))[1]
            data["results"][f"{state.preset}:{state.side}"] = {
                "verdict":state.verdict,"observation":state.note,"handling":state.handling,
                "targets_m":{s:list(getattr(state,f"{s}_target")) for s in sides},
                "route_status":route.status if route else None,
            }
            path.parent.mkdir(parents=True,exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
            tmp.replace(path)
        else:
            if cmd=="markers" and not state.visualize:
                self.report({"WARNING"},"Enable collision visualization to use movable targets.")
                return {"CANCELLED"}
            initialize(context)
            if state.visualize and COLLECTION not in scene.collection.children:
                overlay(context)
            if cmd in {"preset","sweep"} and state.preset in REGIONS:
                intents = []
                try:
                    for side in sides:
                        def mirror(value):
                            x,y,z = value
                            return (x if side=="L" else -x,y,z)
                        intents.append(SurfaceIntent(side,state.preset,state.offset_height,state.offset_angle,
                              mirror(state.palm_direction) if state.custom_orientation else None,
                              mirror(state.finger_direction) if state.custom_orientation else None,
                              state.finger_curl if state.custom_orientation else None,
                              mirror(state.elbow_direction) if state.custom_elbow else None))
                    run(context,None,{},sweep=cmd=="sweep",intents=intents)
                except ValueError as error:
                    self.report({"ERROR"},str(error))
                    return {"CANCELLED"}
                return {"FINISHED"}
            if cmd in {"preset","sweep"}:
                request, contacts = preset(state.preset,sides)
                for side, xyz in request.wrist_targets.items():
                    setattr(state,f"{side}_target",xyz)
            else:
                if cmd=="markers":
                    collection = bpy.data.collections[COLLECTION]
                    for side in sides:
                        xyz = collection.objects[f"Contact target {side}"].location
                        setattr(state,f"{side}_target",xyz)
                request = Command(wrist_targets={s:getattr(state,f"{s}_target") for s in sides})
                contacts = {}
            run(context,request,contacts,sweep=cmd!="preset")
        redraw(context)
        return {"FINISHED"}


def button(layout,text,command):
    layout.operator("bp8.contact",text=text).command = command


def draw(layout,context):
    scene = context.scene
    state = scene.contact_state
    route = LIVE.get(scene.as_pointer(),(None,None))[1]
    layout.prop(state,"side",expand=True)
    layout.prop(state,"preset")
    if state.preset in REGIONS:
        row = layout.row(align=True)
        row.prop(state,"offset_height")
        row.prop(state,"offset_angle")
        layout.prop(state,"custom_orientation")
        if state.custom_orientation:
            layout.prop(state,"palm_direction")
            layout.prop(state,"finger_direction")
            layout.prop(state,"finger_curl")
        layout.prop(state,"custom_elbow")
        if state.custom_elbow:
            layout.prop(state,"elbow_direction")
    row = layout.row(align=True)
    button(row,"Inspect endpoint","preset")
    button(row,"Sweep","sweep")
    button(row,"Pause / resume","pause")
    layout.prop(state,"speed")
    layout.prop(state,"handling")
    layout.prop(state,"visualize")
    for side in SIDES if state.side=="B" else (state.side,):
        layout.prop(state,f"{side}_target")
    row = layout.row(align=True)
    button(row,"Move to XYZ","target")
    if state.visualize:
        button(row,"Use target markers","markers")
    box = layout.box()
    if route:
        box.label(text="Contact proximity" if route.status=="CONTACT" else route.status.replace("_"," ").title())
        box.label(text=f"Route · {route.policy} · {route.runtime_ms:.0f} ms")
        ctrl = LIVE[scene.as_pointer()][0]
        for side,evidence in ctrl.last_anatomy.items():
            gap = evidence["palm_gap_mm"]
            if gap is not None:
                box.label(text=f"{side} palm gap {gap:.1f} mm · {evidence['surface'] }")
            box.label(text=f"{side} palm angle error {evidence['palm_angle_deg']:.1f}°")
        for side,error in route.errors_mm.items():
            box.label(text=f"{side} wrist error {error:.1f} mm")
        if route.hit:
            hit = route.hit
            box.label(text=f"{hit.limb} {hit.member} / {hit.obstacle}")
            box.label(text=f"Blocked sweep depth {hit.depth_m*1000:.1f} mm")
            box.label(text="Point "+", ".join(f"{v:.3f}" for v in hit.point_m)+" m")
        for side,(gap,surface,point) in route.contacts.items():
            box.label(text=f"{side} contact near {surface} · {gap*1000:.1f} mm gap")
            box.label(text="Point "+", ".join(f"{e:.3f}" for e in point)+" m")
    else:
        box.label(text="Select a movement or enter a wrist target.")
    for names in (("Front","Rear","Side"),("Three-quarter","Close-up")):
        row = layout.row(align=True)
        for name in names:
            button(row,name,"view:"+name)
    button(layout,"Reset original neutral","reset")
    layout.prop(state,"verdict")
    layout.prop(state,"note")
    button(layout,"Save owner result","record")


def register():
    bpy.utils.register_class(ContactState)
    bpy.utils.register_class(ContactCommand)
    bpy.types.Scene.contact_state = PointerProperty(type=ContactState)


def unregister():
    if bpy.context.scene:
        leave(bpy.context)
    PLAY.clear()
    LIVE.clear()
    OVERLAYS.clear()
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    del bpy.types.Scene.contact_state
    bpy.utils.unregister_class(ContactCommand)
    bpy.utils.unregister_class(ContactState)

