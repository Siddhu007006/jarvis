"""Inspect pinned native hand joints, weights, seams and available shape data."""
from collections import Counter
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.hand23.profile import HandAnatomy
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json,sha


def main():
    master=ROOT/"BlackPrince_Master.blend"
    assert Path(bpy.data.filepath).samefile(master)
    model=HandAnatomy(load_anatomy())
    assert sha(master)==model.source_sha256
    rig,skin=bpy.data.objects["Armature"],bpy.data.objects["body"]
    records={}
    for side,frame in model.hands.items():
        region={model.segments[k].bone for k in (frame.wrist,*frame.parents)}
        groups={g.index:g.name for g in skin.vertex_groups}
        w=Counter()
        points=[]
        ids=set()
        for v in skin.data.vertices:
            active=[groups[g.group] for g in v.groups if g.weight>.015 and groups[g.group] in region]
            if active:
                points.append(tuple(v.co))
                ids.add(v.index)
                w.update(active)
        edge=Counter(tuple(sorted(e)) for p in skin.data.polygons for e in p.edge_keys)
        bones={}
        for k in (frame.wrist,*frame.parents):
            b=rig.pose.bones[model.segments[k].bone]
            bones[k]={"bone":b.name,"parent":b.parent.name,"deform":b.bone.use_deform,
                      "connected":b.bone.use_connect,"weight_vertices":w[b.name],
                      "head_m":list(b.bone.head_local),"tail_m":list(b.bone.tail_local),
                      "constraints":[c.type for c in b.constraints]}
        records[side]={"bones":bones,"axis":frame.axis,"palmar":frame.palmar,"radial":frame.radial,
                       "palm_length_m":frame.palm_length,"region_vertices":len(points),
                       "coincident_bind_vertex_candidates":len(points)-len(np.unique(np.round(points,6),axis=0)),
                       "open_mesh_edges":sum(n==1 and a in ids and b in ids for (a,b),n in edge.items())}
    shapes=skin.data.shape_keys
    report={"master_sha256":model.source_sha256,"sides":records,
            "shapes":[k.name for k in shapes.key_blocks] if shapes else [],
            "armature_flags":[{"name":m.name,"dual_quaternion":m.use_deform_preserve_volume}
                               for m in skin.modifiers if m.type=="ARMATURE"]}
    atomic_json(ROOT/"staging/UES-2.3/verification/rig.json",report)
    print("UES23_RIG",[(s,v["region_vertices"],len(v["bones"])) for s,v in records.items()],flush=True)


if __name__=="__main__":
    main()
