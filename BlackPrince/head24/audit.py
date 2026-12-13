"""Read the original pinned character in Blender and inventory cervical support."""
from collections import Counter
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from BlackPrince.ues.publication import atomic_json, sha

OUT = Path(__file__).resolve().parents[1] / "staging/UES-2.4/verification/rig.json"
rig = next(o for o in bpy.data.objects if o.type=="ARMATURE")
skin = bpy.data.objects["body"]
assert sha(bpy.data.filepath) == "bdb655639f4514927a978b94711f48c469ff0434c6cd743868a4ea064b5bda74"
for mesh in (skin,):
    mesh.data.calc_loop_triangles()

bones = {b.name:{"parent":b.parent.name if b.parent else None, "head_m":list(b.head_local),
                "tail_m":list(b.tail_local),"deform":b.use_deform,
                "constraints":[c.type for c in rig.pose.bones[b.name].constraints]}
         for b in rig.data.bones if b.name in ("spine","chest","neck","head") or
         any(x in b.name.lower() for x in ("hair","jaw","neck"))}
objects = {}
for o in bpy.data.objects:
    if o.type!="MESH":
        continue
    groups = {g.index:g.name for g in o.vertex_groups}
    counts = Counter(groups[g.group] for v in o.data.vertices for g in v.groups
                     if g.weight>.001 and groups[g.group] in bones)
    objects[o.name] = {"vertices":len(o.data.vertices),"weights":dict(counts),
                      "armature_modifiers":[(m.object.name,m.use_deform_preserve_volume)
                                            for m in o.modifiers if m.type=="ARMATURE" and m.object],
                      "shape_keys":[k.name for k in o.data.shape_keys.key_blocks] if o.data.shape_keys else [],
                      "world_is_identity":np.allclose(np.asarray(o.matrix_world),np.eye(4))}
edges = Counter()
for p in skin.data.polygons:
    edges.update(tuple(sorted(k)) for k in p.edge_keys)
neck, head = (np.asarray(rig.data.bones[n].head_local) for n in ("neck","head"))
xyz = np.array([tuple(v.co) for v in skin.data.vertices])
band = (xyz[:,2]>neck[2]-.010)&(xyz[:,2]<head[2]+.020)&(np.abs(xyz[:,0])<.065)
boundary = [tuple(map(int,e)) for e,count in edges.items() if count==1 and band[list(e)].all()]
wear = bpy.data.objects["cloth1"]
assert bpy.context.scene
row = {"master_sha256":sha(bpy.data.filepath),"blender":bpy.app.version_string,
       "bones":bones,"objects":objects,"skin_local_band_vertices":int(band.sum()),
       "skin_local_boundary_edges":len(boundary),"skin_local_boundary_edge_ids":boundary[:40],
       "neck_to_head_length_m":float(np.linalg.norm(head-neck)),
       "material_slots":{o.name:[s.name for s in o.material_slots] for o in (skin,wear)}}
atomic_json(OUT,row)
print("UES24_RIG",row["neck_to_head_length_m"],row["skin_local_band_vertices"],
      row["skin_local_boundary_edges"],flush=True)
