"""Compare real deformations with the same bones and with the new elevation controller."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

root=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(root/"movement_lab"))
from black_prince_movement_lab.motion import get_motion,readco
from black_prince_movement_lab.structural_shoulder import Structure, drive

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
adapter=Structure(m)
m.body.data.calc_loop_triangles()
tris=np.asarray([t.vertices[:] for t in m.body.data.loop_triangles])
def triangles(points):
    p=points[tris]
    return np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1)
area0=triangles(adapter.basis)

scene=bpy.context.scene
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=440
scene.render.resolution_y=400
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
look=scene.display.shading
look.color_type="OBJECT";look.light="STUDIO";look.show_shadows=False;look.show_cavity=True
look.cavity_type="BOTH"
m.body.color=(.72,.51,.39,1.)
m.cloth.color=(.24,.44,.61,1.)
camera=bpy.data.objects.new("Skin audit",bpy.data.cameras.new("Skin audit"))
scene.collection.objects.link(camera)
scene.camera=camera
camera.data.type="ORTHO";camera.data.ortho_scale=.29
folder=root/"verification"/"trial"
folder.mkdir(exist_ok=True)
rows=[]


def observe(side,mode):
    adapter.weld.show_viewport=False
    graph=bpy.context.evaluated_depsgraph_get()
    b=readco(m.body.evaluated_get(graph).data.vertices)
    distance=np.linalg.norm(adapter.basis-adapter.patches[side].socket,axis=1)
    ids=(distance[tris]<.086).all(axis=1)&(area0>2e-8)
    ratio=triangles(b)[ids]/area0[ids]
    rows.append({"side":side,"mode":mode,"n":len(ratio),"p05":float(np.quantile(ratio,.05)),
                 "max":float(np.max(ratio)),"under_32":int(np.sum(ratio<.32))})
    adapter.weld.show_viewport=adapter.weld.show_render
    bpy.context.view_layer.update()


def view(s,angle,label,skin):
    sign=1 if s=="L" else -1
    focus=Vector((sign*.14,-.015,1.379))
    for ob in scene.objects:
        if ob.type=="MESH":
            ob.hide_render=(ob.name!="body") if skin else ob.name.startswith("BP8 ")
    for name,direction in (("front",(0,-1,0)),("rear",(0,1,0)),("side",(sign,0,0)),("3q",(.72*sign,-1,.12))):
        camera.location=focus+Vector(direction).normalized()*2
        camera.rotation_euler=(focus-camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath=str(folder/f"{s}_{angle}_{label}_{'skin' if skin else 'dressed'}_{name}.png")
        bpy.ops.render.render(write_still=True)


for s,angle in (("L",153),("R",160)):
    watch={s:{"flex":angle,"elbow":20,"roll":15}}
    adapter.disable()
    m.apply(watch)
    observe(s,"baseline")
    adapter.apply()
    observe(s,"same_bones")
    view(s,angle,"same_bones",True)
    view(s,angle,"same_bones",False)
    adapter.disable()
    m.apply({s:{"elbow":20}})
    report=drive(m,adapter,{s:(angle,0.,15.)})
    observe(s,"coordinated")
    view(s,angle,"coordinated",True)
    view(s,angle,"coordinated",False)
    print("OVERHEAD_TRIAL",s,angle,report,flush=True)
(root/"verification"/"trial.json").write_text(json.dumps(rows,indent=2),encoding="utf-8")
print("SURFACE_TRIALS",rows,flush=True)
