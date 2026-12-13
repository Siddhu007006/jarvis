"""Inventory native facial geometry, weights, source deltas and VRM bindings."""
from collections import Counter
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.ues.publication import atomic_json, read, sha

OUT=ROOT/"staging/UES-2.6/verification"
body=bpy.data.objects["body"]
rig=bpy.data.objects["Armature"]
manifest=read(ROOT/"capabilities/ues_body_v1.json")
assert sha(bpy.data.filepath)==manifest["source"]["master_sha256"]
skin=body.data
skin.calc_loop_triangles()
keys=skin.shape_keys.key_blocks
basis=np.asarray([tuple(v.co) for v in keys[0].data])
x,y,z=basis.T
regions={
    "forehead":(z>1.579)&(z<1.633)&(y<-.06),
    "brow":(z>1.569)&(z<1.604)&(y<-.068),
    "orbital":(z>1.535)&(z<1.580)&(abs(x)>.013)&(y<-.06),
    "cheek":(z>1.502)&(z<1.544)&(abs(x)>.014)&(y<-.065),
    "nose":(z>1.518)&(z<1.565)&(abs(x)<.014)&(y<-.08),
    "mouth":(z<1.515)&(z>1.478)&(abs(x)<.028)&(y<-.055),
}
rows={}
for k in list(keys)[1:]:
    if k.name.startswith("BP7"):
        continue
    delta=np.asarray([tuple(v.co) for v in k.data])-basis
    mag=np.linalg.norm(delta,axis=1)
    record={}
    for n,mask in regions.items():
        sel=mask&(mag>.00015)
        record[n]={"moved":int(sel.sum()),"peak_mm":float(1000*mag[mask].max(initial=0)),
                   "mean_xyz_mm":list(1000*delta[sel].mean(axis=0)) if sel.any() else None}
    rows[k.name]={"regions":record,"peak_mm":float(1000*mag.max()),"relative_to":k.relative_key.name}
landmarks={}
names={g.index:g.name for g in body.vertex_groups}
for n,mask in regions.items():
    pts=basis[mask]
    ids=np.flatnonzero(mask)
    groups=Counter(names[g.group] for i in ids for g in skin.vertices[int(i)].groups if g.weight>.05)
    landmarks[n]={"vertices":int(mask.sum()),"median_xyz_m":np.median(pts,axis=0).tolist(),
                  "triangles_touching_region":sum(any(mask[i] for i in t.vertices) for t in skin.loop_triangles),
                  "vertex_weight_groups":dict(groups)}
face=(y<-.06)&(z>1.482)&(z<1.642)
edges=Counter(tuple(sorted(pair)) for p in skin.polygons for pair in p.edge_keys)
manifest_vrm=manifest["expressions"]
atomic_json(OUT/"rig.json",{"schema":"mk37.ues2.facial_rig_audit/1","blender":bpy.app.version_string,
     "master_sha256":sha(bpy.data.filepath),"skin_vertices":len(skin.vertices),
     "skin_triangles":len(skin.loop_triangles),"face_boundary_edges":int(sum(k==1 and face[a] and face[b]
         for (a,b),k in edges.items())),"regions":landmarks,"source_deltas":rows,
     "facial_bones":[{"id":s["id"],"bone":s["blender_bone"],"parent":s["parent"],
         "weighted":s["weighted_mesh_vertices"]} for s in manifest["segments"] if s["region"]=="face"],
     "head_constraints":[x.type for x in rig.pose.bones["head"].constraints],
     "vrm1_expressions":{k:v.get("morphs",[]) for k,v in manifest_vrm["vrm1"].items()}})
print("UES26_RIG",len(skin.vertices),len(rows),{k:x["vertices"] for k,x in landmarks.items()},flush=True)
