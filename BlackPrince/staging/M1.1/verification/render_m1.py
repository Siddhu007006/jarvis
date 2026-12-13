"""Render the baseline and M1.1 under matched high-elevation poses."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

root=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(root/"movement_lab"))
from black_prince_movement_lab.generalized import Controller
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.motor_lab import fixture, hide_fixture
from black_prince_movement_lab.scenarios import command_for

folder=root/"verification"/"renders"
folder.mkdir(exist_ok=True)
m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
ctrl=Controller(m)
scene=bpy.context.scene
cam_data=bpy.data.cameras.new("M1.1 review")
cam=bpy.data.objects.new("M1.1 review",cam_data)
scene.collection.objects.link(cam)
scene.camera=cam
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=480
scene.render.resolution_y=450
scene.render.resolution_percentage=100
s=scene.display.shading
s.light="STUDIO"
s.color_type="OBJECT"
s.show_shadows=False
s.show_cavity=True
s.cavity_type="BOTH"
for name,color in {"body":(.72,.51,.39,1.),"cloth1":(.26,.49,.66,1.),
                   "hair":(.38,.30,.34,1.),"emote":(.33,.24,.22,1.),"metal":(.42,.33,.32,1.)}.items():
    bpy.data.objects[name].color=color
cam_data.type="ORTHO"


def view(name,target,direction,scale):
    cam.data.ortho_scale=scale
    cam.location=target+Vector(direction).normalized()*2
    cam.rotation_euler=(target-cam.location).to_track_quat("-Z","Y").to_euler()
    scene.render.filepath=str(folder/(name+".png"))
    bpy.ops.render.render(write_still=True)


for side,angle in (("L",153),("R",160)):
    config = {side:{"flex":angle,"elbow":20,"roll":15}}
    ctrl.residual.reset()
    m.apply(config)
    target=Vector(((1 if side=="L" else -1)*.138,-.01,1.377))
    for variation in ("baseline","M1.1"):
        if variation=="M1.1":
            ctrl.residual.evaluate()
        for tag,direction in (("front",(0,-1,0)),("side",((1 if side=="L" else -1),0,0)),
                              ("3q",((.70 if side=="L" else -.70),-1,.05))):
            view(f"{side}_{angle}_{variation}_{tag}",target,direction,.34)
for case in ("grip.L.cylinder.0.035","grip.R.sphere.0.022","bilateral.palms","bilateral.index"):
    request = command_for(ctrl,case)
    result = ctrl.execute(request)
    fixture(request)
    if request.grips:
        obj=next(iter(request.grips.values()))
        target=Vector(obj.center)
        scale=.265
    else:
        target=Vector((0,-.27,1.40))
        scale=.74
    view(case,target,(.56,-1,.14),scale)
    print("RENDERED_M1_CASE",case,result["status"],flush=True)
hide_fixture()
