"""Render equal-pose, skin-only distal comparisons in Blender, without saving pose edits."""
import sys
from pathlib import Path

import bpy
from mathutils import Vector

s=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(s/"movement_lab"))
from black_prince_movement_lab.distal import DistalController
from black_prince_movement_lab.distal_cases import sweep
from black_prince_movement_lab.distal_lab import STANCE
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.motor_contract import Command

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
m.apply(STANCE)
controller=DistalController(m)
scene=bpy.context.scene
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=448
scene.render.resolution_y=400
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
shade=scene.display.shading
shade.light="STUDIO"
shade.color_type="OBJECT"
shade.show_shadows=False
shade.show_cavity=True
shade.cavity_type="BOTH"
m.body.color=(.72,.52,.42,1.)
for ob in scene.objects:
    if ob.type=="MESH":
        ob.hide_render=ob!=m.body
cam=bpy.data.objects.new("Distal review",bpy.data.cameras.new("Distal review"))
scene.collection.objects.link(cam)
scene.camera=cam
cam.data.type="ORTHO"
folder=s/"verification"/"review_release"
folder.mkdir(exist_ok=True)


def aim(side,region,view):
    arm=controller.limbs[side]
    p={"elbow":arm.lower.head,"forearm":arm.lower.head.lerp(arm.hand.head,.56),"wrist":arm.hand.head}[region]
    sign=1 if side=="L" else -1
    direction={"front":(0,-1,.1),"rear":(0,1,.08),"side":(sign,0,.3),"3q":(.72*sign,-1,.38)}[view]
    cam.data.ortho_scale=.205 if region!="forearm" else .34
    cam.location=p+Vector(direction).normalized()*2
    cam.rotation_euler=(p-cam.location).to_track_quat("-Z","Y").to_euler()


def frame(p):
    scene.render.filepath=str(p)
    bpy.ops.render.render(write_still=True)


for side in ("L","R"):
    for case,key,region,t in (("elbow_peak","elbow","elbow",.5),("supinated","twist_70","forearm",.75),
                               ("pronated","twist_110","forearm",.25),("wrist_combined","combined","wrist",.19)):
        req=Command(joints=sweep(key,side,t))
        for label in ("raw","corrected"):
            controller.execute(req,correct=label=="corrected")
            for view in ("front","rear","side","3q"):
                aim(side,region,view)
                frame(folder/f"{side}_{case}_{label}_{view}.png")
scene.render.resolution_x=384
scene.render.resolution_y=352
for name,key,region,side,view in (("elbow_raise","elbow","elbow","R","3q"),
                                    ("forearm_roll","twist_70","forearm","L","3q"),
                                    ("wrist_combined","combined","wrist","R","3q")):
    for variant in ("raw","corrected"):
        dst=folder/f"{name}_{variant}"
        dst.mkdir(exist_ok=True)
        for i in range(81):
            controller.execute(Command(joints=sweep(key,side,i/80)),correct=variant=="corrected")
            aim(side,region,view)
            frame(dst/f"{i:03}.png")
        print("M1B_MOTION_FRAMES",name,variant,81,flush=True)
