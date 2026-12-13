"""Reproduce the rejected high-angle skin pose independently of the garment and timeline."""
import collections
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

STAGE=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(STAGE/"movement_lab"))
from black_prince_movement_lab.motion import get_motion, readco

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
q=m.rig.pose.bones
mesh=m.body.data
mesh.calc_loop_triangles()
basis=readco(m.body.data.shape_keys.reference_key.data)
edges=np.array([e.vertices[:] for e in mesh.edges])
tri=np.array([f.vertices[:] for f in mesh.loop_triangles])
def areas(x):
    p=x[tri]
    return np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1)*.5
a0=areas(basis)
edge_use=collections.Counter(tuple(sorted((p.vertices[i-1],v))) for p in mesh.polygons for i,v in enumerate(p.vertices))
center={s:np.array(q["arm_Upper_"+s].bone.head_local) for s in "LR"}
groupnames=[g.name for g in m.body.vertex_groups]
near={}
for s in "LR":
    d=np.linalg.norm(basis-center[s],axis=1)
    near[s]=np.flatnonzero(d<.086)
groups={s:collections.Counter(groupnames[g.group] for i in near[s] for g in mesh.vertices[int(i)].groups if g.weight>.001)
        for s in "LR"}
report={"armature":{n:{"head":list(b.bone.head_local),"tail":list(b.bone.tail_local),
                     "parent":b.parent.name if b.parent else None,"constraints":[k.type for k in b.constraints]}
                    for n,b in q.items() if n in ("chest","neck") or n.startswith(("shoulder","arm_Upper"))},
        "armature_modifiers":[{"name":mod.name,"type":mod.type,"mode":getattr(mod,"use_deform_preserve_volume",None)}
                              for mod in m.body.modifiers],
        "skin":{s:{"vertex_count":len(near[s]),"groups":dict(groups[s]),"open_edges":[list(edge) for edge,k in edge_use.items()
                    if k==1 and np.linalg.norm(basis[list(edge)].mean(axis=0)-center[s])<.08],
                    "nonmanifold_edges":sum(k>2 and np.linalg.norm(basis[list(e)].mean(axis=0)-center[s])<.08
                                            for e,k in edge_use.items())} for s in "LR"},"poses":[]}
scene=bpy.context.scene
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=440
scene.render.resolution_y=400
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
shade=scene.display.shading
shade.color_type="OBJECT";shade.light="STUDIO";shade.show_shadows=False;shade.show_cavity=True
shade.cavity_type="BOTH"
m.body.color=(.72,.51,.39,1.)
m.cloth.color=(.24,.44,.61,1.)
camera=bpy.data.objects.new("Skin audit",bpy.data.cameras.new("Skin audit"))
scene.collection.objects.link(camera)
scene.camera=camera
camera.data.type="ORTHO";camera.data.ortho_scale=.28
folder=STAGE/"verification"/"baseline"
folder.mkdir(exist_ok=True)
def image(s,variation,frame,view,direction):
    target=Vector((.14 if s=="L" else -.14,-.015,1.379))
    camera.location=target+Vector(direction).normalized()*2
    camera.rotation_euler=(target-camera.location).to_track_quat("-Z","Y").to_euler()
    scene.render.filepath=str(folder/f"{s}_{frame}_{variation}_{view}.png")
    bpy.ops.render.render(write_still=True)

for s in "LR":
    sign=1 if s=="L" else -1
    for axis in ("abd","flex"):
        for angle in (90,120,145,153,160):
            m.apply({s:{axis:angle,"elbow":20,"roll":15}})
            graph=bpy.context.evaluated_depsgraph_get()
            x=readco(m.body.evaluated_get(graph).data.vertices)
            ratios=areas(x)/np.maximum(a0,1e-12)
            neighborhood=np.isin(tri,near[s]).all(axis=1)&(a0>1e-8)
            suspect=np.flatnonzero(neighborhood & (ratios<.32))
            report["poses"].append({"side":s,"axis":axis,"command":angle,
                "humerus":list((q["arm_Upper_"+s].tail-q["arm_Upper_"+s].head).normalized()),
                "clavicle":list((q["shoulder_"+s].tail-q["shoulder_"+s].head).normalized()),
                "compressed_triangles":len(suspect),"area_p05":float(np.quantile(ratios[neighborhood],.05)),
                "worst":[{"ids":tri[i].tolist(),"bind":basis[tri[i]].mean(axis=0).tolist(),
                          "pose":x[tri[i]].mean(axis=0).tolist(),"ratio":float(ratios[i])}
                         for i in sorted(suspect,key=lambda u:ratios[u])[:16]]})
            if axis!="flex" or angle not in (153,160) or (angle==153)!=(s=="L"):
                continue
            for variation in ("dressed","skin"):
                for ob in scene.objects:
                    if ob.type=="MESH":
                        ob.hide_render=(ob.name!="body") if variation=="skin" else ob.name.startswith("BP8 ")
                for view,direction in (("front",(0,-1,0)),("rear",(0,1,0)),("side",(sign,0,0)),("3q",(.72*sign,-1,.12))):
                    image(s,variation,angle,view,direction)

(STAGE/"verification"/"baseline.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print("SHOULDER_BASELINE",[(s,len(near[s]),len(report["skin"][s]["open_edges"])) for s in "LR"],flush=True)
