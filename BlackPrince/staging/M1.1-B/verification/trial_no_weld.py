"""First same-skeleton comparison of the live distal envelope and its untreated skin."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

s=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(s/"movement_lab"))
from black_prince_movement_lab.distal import DistalController
from black_prince_movement_lab.motion import get_motion,readco
from black_prince_movement_lab.motor_contract import Command,SIDES

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
m.apply({s:{"abd":48,"flex":21,"elbow":15} for s in SIDES})
actor=DistalController(m)
mesh=m.body.data
mesh.calc_loop_triangles()
tri=np.array([f.vertices[:] for f in mesh.loop_triangles])
basis=actor.basis
scene=bpy.context.scene
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=480
scene.render.resolution_y=448
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
shade=scene.display.shading
shade.light="STUDIO"
shade.color_type="OBJECT"
shade.show_shadows=False
shade.show_cavity=True
shade.cavity_type="BOTH"
m.body.color=(.74,.54,.43,1.)
for obj in scene.objects:
    if obj.type=="MESH":
        obj.hide_render=obj!=m.body
cam=bpy.data.objects.new("Distal trial",bpy.data.cameras.new("Distal trial"))
scene.collection.objects.link(cam)
scene.camera=cam
cam.data.type="ORTHO"
folder=s/"verification"/"trial_no_weld"
folder.mkdir(exist_ok=True)
rows=[]


def area(v):
    q=v[tri]
    return np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1)*.5


bind_area=area(basis)
for side in SIDES:
    limb=actor.limbs[side]
    for label,angles in (("elbow",{"elbow":132,"twist":60}),
                         ("supination",{"elbow":85,"twist":-73}),
                         ("wrist",{"elbow":65,"twist":55,"wrist":49,"dev":18})):
        for mode in ("raw","corrected"):
            feedback=actor.execute(Command(joints={side:angles}),correct=mode=="corrected")
            x=readco(m.body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)
            masks={}
            for name,point,dist in (("elbow",limb.lower.bone.head_local,.065),
                                    ("shaft",limb.lower.bone.head_local.lerp(limb.hand.bone.head_local,.52),.052),
                                    ("wrist",limb.hand.bone.head_local,.045)):
                mask=np.linalg.norm(basis-np.asarray(point),axis=1)<dist
                ids=mask[tri].all(axis=1)&(bind_area>1e-8)
                ratios=area(x)[ids]/bind_area[ids]
                masks[name]={"p05":float(np.quantile(ratios,.05)),"low_area":int(sum(ratios<.32))}
            rows.append({"side":side,"pose":label,"mode":mode,"measured":feedback,"metrics":masks})
            bpy.context.view_layer.update()
            focus=limb.lower.head if label=="elbow" else limb.hand.head if label=="wrist" else limb.lower.head.lerp(limb.hand.head,.52)
            cam.data.ortho_scale=.20 if label!="supination" else .31
            for strview,d in (("inner",(0,-1,.63)),("outer",(.75 if side=="L" else -.75,-1,.38))):
                cam.location=focus+Vector(d).normalized()*2
                cam.rotation_euler=(focus-cam.location).to_track_quat("-Z","Y").to_euler()
                scene.render.filepath=str(folder/f"{side}_{label}_{mode}_{strview}.png")
                bpy.ops.render.render(write_still=True)
        print("M1B_TRIAL",side,label,{r["mode"]:r["metrics"][label if label!="supination" else "shaft"] for r in rows[-2:]},flush=True)

(s/"verification"/"trial_no_weld.json").write_text(json.dumps(rows,indent=2),encoding="utf-8")
