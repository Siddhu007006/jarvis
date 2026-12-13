"""Inventory the pinned model's ocular geometry in native Blender."""
from collections import Counter
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.ues.publication import atomic_json, read, sha

STAGE = ROOT/"staging/UES-2.5"
rig = bpy.data.objects["Armature"]
body = bpy.data.objects["body"]
assert sha(bpy.data.filepath)==read(ROOT/"staging/UES-2.4/publication.json")["assets"]["BlackPrince_Master.blend"]
manifest = read(ROOT/"capabilities/ues_body_v1.json")
eyes = {b.name:{"pivot_m":list(b.head_local),"tail_m":list(b.tail_local),"parent":b.parent.name,
                 "deform":b.use_deform,"constraints":[x.type for x in rig.pose.bones[b.name].constraints]}
        for b in rig.data.bones if "eye" in b.name.lower()}
keys = body.data.shape_keys.key_blocks
xyz = np.array([tuple(v.co) for v in keys[0].data])
ocular = {}
for n,b in eyes.items():
    g = body.vertex_groups.get(n)
    if not g:
        continue
    weights = {v.index:next((r.weight for r in v.groups if r.group==g.index),0.)
               for v in body.data.vertices}
    ids = [i for i,w in weights.items() if w>.01]
    strong = [i for i in ids if weights[i]>.99]
    material = Counter(body.material_slots[p.material_index].name for p in body.data.polygons
                       if any(i in strong for i in p.vertices))
    print(n,b,"weighted",len(ids),"rigid",len(strong),"materials",material,flush=True)
    ocular[n] = {"weighted_ids":ids,"rigid_ids":strong,"materials":dict(material),
                "bounds":[xyz[strong].min(axis=0).tolist(),xyz[strong].max(axis=0).tolist()] if strong else None}
morphs = {}
for key in list(keys)[1:]:
    if not any(n in key.name.lower() for n in ("blink","eye","wink","look","lid","ウインク","まばたき")):
        continue
    delta = np.array([tuple(v.co) for v in key.data])-xyz
    ids = np.flatnonzero(np.linalg.norm(delta,axis=1)>1e-6)
    changed = set(ids)
    morphs[key.name] = {"vertices":len(ids),"left":int((xyz[ids,0]>0).sum()),
        "right":int((xyz[ids,0]<0).sum()),"peak_mm":float(np.linalg.norm(delta,axis=1).max()*1000),
        "relative_to":key.relative_key.name,"weighted_eye_vertices":{n:sum(i in changed for i in q["rigid_ids"])
                                                                  for n,q in ocular.items()}}
vrm = manifest.get("expressions",{})
row = {"master_sha256":sha(bpy.data.filepath),"blender":bpy.app.version_string,
       "bones":eyes,"ocular":ocular,"morphs":morphs,"manifest_keys":list(manifest),
       "objects":{o.name:[s.name for s in o.material_slots] for o in bpy.data.objects if o.type=="MESH"},
       "body_key_drivers":[d.data_path for d in body.data.shape_keys.animation_data.drivers]
                          if body.data.shape_keys.animation_data else [],
       "material_images":{m.name:[n.image.name for n in m.node_tree.nodes if n.type=="TEX_IMAGE" and n.image]
                          for m in body.data.materials if m and m.node_tree}}
atomic_json(STAGE/"verification/rig.json",row)
print("Ocular channel count",len(morphs),flush=True)
