"""Separate actual open skin from coincident UV-split edges and profile local chain weights."""
import collections
import json
from pathlib import Path

import bpy
from mathutils.kdtree import KDTree
root=Path(__file__).resolve().parent
ob=bpy.data.objects["body"]
mesh=ob.data
if mesh.shape_keys:
    bind=mesh.shape_keys.reference_key.data
else:
    bind=mesh.vertices
occurrences=collections.Counter(tuple(sorted((p.vertices[i-1],v))) for p in mesh.polygons for i,v in enumerate(p.vertices))
boundary={e for e,k in occurrences.items() if k==1}
kd=KDTree(len(bind))
for i,v in enumerate(bind):
    kd.insert(v.co,i)
kd.balance()
def companions(i):
    return {j for _,j,_ in kd.find_range(bind[i].co,.000015) if j!=i}
prior=json.loads((root/"baseline.json").read_text(encoding="utf-8"))
rig=bpy.data.objects["Armature"]
groups=[g.name for g in ob.vertex_groups]
result={}
for s in "LR":
    old=prior["skin"][s]["open_edges"]
    clash=[]
    for a,b in old:
        seam=[(x,y) for x in companions(a) for y in companions(b) if tuple(sorted((x,y))) in boundary]
        clash.append({"edge":[a,b],"coplanar_seam_pair":seam,"position":[[(round(t,6)) for t in bind[i].co] for i in (a,b)]})
    nearby=[i for i,v in enumerate(bind) if (v.co-rig.data.bones["arm_Upper_"+s].head_local).length<.105]
    result[s]={"coincident_edge_count":sum(bool(e["coplanar_seam_pair"]) for e in clash),"edges":clash,
               "patch":[{"id":i,"xyz":list(bind[i].co),"coincident":sorted(companions(i)),
                         "weights":{groups[g.group]:g.weight for g in mesh.vertices[i].groups if g.weight>1e-8}}
                        for i in nearby]}
(root/"bind_boundaries.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
print("BIND_BOUNDARIES",[(s,len(r["edges"]),r["coincident_edge_count"],len(r["patch"])) for s,r in result.items()],flush=True)
