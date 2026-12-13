"""Inspect the actual elbow, forearm and wrist bind and legacy deformation."""
import collections
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

stage=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(stage/"movement_lab"))
from black_prince_movement_lab.motion import get_motion,readco

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
skin=m.body.data
skin.calc_loop_triangles()
tri=np.asarray([x.vertices[:] for x in skin.loop_triangles])
bind=readco(m.body.data.shape_keys.reference_key.data)
edge_use=collections.Counter(tuple(sorted((p.vertices[j-1],v))) for p in skin.polygons for j,v in enumerate(p.vertices))
gn=[g.name for g in m.body.vertex_groups]
weights=[{gn[g.group]:g.weight for g in v.groups} for v in skin.vertices]


def area(v):
    q=v[tri]
    return np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1)*.5


a0=area(bind)
report={"bone_and_bind":{},"legacy_variants":[]}
scene=bpy.context.scene
scene.render.engine="BLENDER_WORKBENCH"
scene.render.resolution_x=490
scene.render.resolution_y=440
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
shade=scene.display.shading
shade.color_type="OBJECT";shade.light="STUDIO";shade.show_shadows=False;shade.show_cavity=True
shade.cavity_type="BOTH"
m.body.color=(.74,.54,.43,1.)
for obj in scene.objects:
    if obj.type=="MESH":
        obj.hide_render=obj!=m.body
camera=bpy.data.objects.new("Distal baseline",bpy.data.cameras.new("Distal baseline"))
scene.collection.objects.link(camera);scene.camera=camera;camera.data.type="ORTHO"
folder=stage/"verification"/"baseline"
folder.mkdir(exist_ok=True)

for side in ("L","R"):
    def bp(name): return m.rig.pose.bones[name+"_"+side]
    names=("arm_Upper","arm_UpperS","arm_Lower","arm_LowerS","hand","index1","little1","thumb1")
    elbow=bp("arm_Lower").bone.head_local
    wrist=bp("hand").bone.head_local
    shaft=(wrist-elbow).normalized()
    radial=(bp("index1").bone.head_local-bp("little1").bone.head_local)
    radial=(radial-shaft*radial.dot(shaft)).normalized()
    palmar=shaft.cross(radial)
    if palmar.z>0:
        palmar=-palmar
    axial=(bind-np.asarray(elbow))@np.asarray(shaft)
    radius=np.linalg.norm(bind-np.asarray(elbow)-axial[:,None]*np.asarray(shaft),axis=1)
    zones={"elbow":(np.abs(axial)<.065)&(radius<.070),
           "shaft":(axial>.045)&(axial<bp("arm_Lower").bone.length-.03)&(radius<.055),
           "wrist":(np.abs(axial-bp("arm_Lower").bone.length)<.046)&(radius<.050)}
    geom={}
    for label,mask in zones.items():
        geom[label]={"vertices":int(mask.sum()),"edges":sum(1 for (a,b),i in edge_use.items() if i==1 and mask[a] and mask[b]),
           "groups":dict(collections.Counter(n for i in np.flatnonzero(mask) for n,w in weights[i].items() if w>.03))}
    report["bone_and_bind"][side]={"bones":{name:{"head":list(bp(name).bone.head_local),"tail":list(bp(name).bone.tail_local),
                                                "constraint_types":[c.type for c in bp(name).constraints],
                                                "parent":bp(name).parent.name} for name in names},
                                 "palmar":list(palmar),"radial":list(radial),"zones":geom}
    for label,params in (("neutral",{"elbow":10}),("elbow",{"elbow":130}),
                         ("twist",{"elbow":85,"twist":65,"distributed":True}),
                         ("wrist",{"elbow":65,"twist":52,"wrist":53,"dev":18})):
        m.apply({side:{"abd":48,"flex":21,**params}})
        x=readco(m.body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)
        ratio=area(x)/np.maximum(1e-12,a0)
        rec={}
        for z,mask in zones.items():
            rt=ratio[mask[tri].all(axis=1) & (a0>1e-8)]
            rec[z]={"p05":float(np.quantile(rt,.05)),"minimum":float(rt.min()),
                    "under32pct":int((rt<.32).sum())}
        report["legacy_variants"].append({"side":side,"pose":label,"regions":rec})
        lower=bp("arm_Lower");hand=bp("hand")
        focus=(lower.head if label=="elbow" else hand.head if label=="wrist" else lower.head.lerp(hand.head,.52))
        camera.data.ortho_scale=.225 if label in ("elbow","wrist") else .30
        direction=Vector((.77 if side=="L" else -.77,-1,.38))
        camera.location=focus+direction.normalized()*2
        camera.rotation_euler=(focus-camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath=str(folder/f"{side}_{label}.png")
        bpy.ops.render.render(write_still=True)
(stage/"verification"/"baseline.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print("DISTAL_BASELINE_COMPLETE",flush=True)
