"""Trace the dark rear/side crease and compare the local effect of humeral roll."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

root=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(root/"movement_lab"))
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.structural_shoulder import Structure,drive

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
adapter=Structure(m)
scene=bpy.context.scene
camera=bpy.data.objects.new("Cleft check",bpy.data.cameras.new("Cleft check"))
scene.collection.objects.link(camera)
scene.camera=camera
camera.data.type="ORTHO";camera.data.ortho_scale=.29
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=440;scene.render.resolution_y=400;scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
look=scene.display.shading
look.color_type="OBJECT";look.light="STUDIO";look.show_shadows=False
look.show_cavity=True;look.cavity_type="BOTH"
m.body.color=(.72,.51,.39,1.)
for o in scene.objects:
    if o.type=="MESH":
        o.hide_render=o.name!="body"
folder=root/"verification"/"roll_study"
folder.mkdir(exist_ok=True)
report={}
for roll in (-30,0,15):
    m.apply({"L":{"elbow":20}})
    drive(m,adapter,{"L":(153.,0.,roll)})
    focus=Vector((.14,-.015,1.379))
    for name,direction,xy in (("rear",(0,1,0),((273,130),(278,141),(288,139),(298,132),(260,142))),
                              ("side",(1,0,0),((267,150),(273,143),(279,147),(273,151),(287,153)))):
        camera.location=focus+Vector(direction)*2
        camera.rotation_euler=(focus-camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath=str(folder/f"{name}_{roll}.png")
        bpy.ops.render.render(write_still=True)
        adapter.weld.show_viewport=False
        bpy.context.view_layer.update()
        body=m.body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        faces=[p.vertices[:] for p in body.polygons]
        tree=BVHTree.FromPolygons([list(v.co) for v in body.vertices],faces)
        rotation=camera.rotation_euler.to_quaternion()
        along=rotation@Vector((0,0,-1))
        rec=[]
        for px,py in xy:
            ray=camera.location+rotation@Vector(((px/440-.5)*.29,(.5-py/400)*.29*400/440,0))
            hits=[]
            for _ in range(5):
                p,n,i,d=tree.ray_cast(ray,along,3.0)
                if p is None:
                    break
                ids=faces[i]
                hits.append({"verts":list(ids),"world":list(p),"facing":n.dot(-along),
                             "bind_centroid":adapter.basis[list(ids)].mean(axis=0).tolist()})
                ray=p+along*.00008
            rec.append({"pixel":[px,py],"hits":hits})
        report[f"{name}_{roll}"]=rec
        adapter.weld.show_viewport=True
(root/"verification"/"cleft_rays.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
