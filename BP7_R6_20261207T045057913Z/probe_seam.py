"""Measure correspondence and isolate weight/morph contributions at the armhole."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np

OUT=Path(sys.argv[sys.argv.index("--")+1])
BODY=bpy.data.objects["body"]
CLOTH=bpy.data.objects["cloth1"]
RIG=bpy.data.objects["Armature"]


def points(obj):
    v=np.empty(len(obj.data.vertices)*3,dtype=np.float32)
    obj.data.vertices.foreach_get("co",v)
    x=v.reshape((-1,3)).astype(float)
    m=np.asarray(obj.matrix_world)
    return x@m[:3,:3].T+m[:3,3]


def weights(obj,vid):
    return {obj.vertex_groups[g.group].name:g.weight for g in obj.data.vertices[vid].groups}


def representative_ids():
    bx=points(BODY)
    cx=points(CLOTH)
    seam={"L":[4213,4356,4223,4355,4145,4148]}
    seam["R"]=[int(np.argmin(np.linalg.norm(bx-bx[i]*[-1,1,1],axis=1))) for i in seam["L"]]
    report={}
    for side,ids in seam.items():
        report[side]=[]
        for i in ids:
            d=np.linalg.norm(cx-bx[i],axis=1)
            garment=np.argsort(d)[:6]
            duplicates=np.flatnonzero(np.linalg.norm(bx-bx[i],axis=1)<.000015)
            neighbors=set()
            for e in BODY.data.edges:
                a,b=e.vertices
                if a in duplicates: neighbors.add(b)
                if b in duplicates: neighbors.add(a)
            neighbors.difference_update(duplicates)
            report[side].append({"body":i,"body_bind":bx[i].tolist(),"body_weights":weights(BODY,i),
                                 "duplicates":duplicates.tolist(),
                                 "neighbors":[{"id":k,"co":bx[k].tolist()} for k in sorted(neighbors)],
                                 "near_cloth":[{"id":int(k),"bind":cx[k].tolist(),"gap_mm":float(d[k]*1000),
                                                "weights":weights(CLOTH,int(k))} for k in garment]})
    return report


def contributions(report):
    sc=bpy.context.scene
    shape=BODY.data.shape_keys
    result={}
    for f in (1,19,28,37,46,73,145,217,229,265,283,301,337):
        sc.frame_set(f)
        bpy.context.view_layer.update()
        gp=bpy.context.evaluated_depsgraph_get()
        actual=points(BODY.evaluated_get(gp))
        garment=points(CLOTH.evaluated_get(gp))
        raw={}
        for side,items in report.items():
            raw[side]=[]
            for item in items:
                i=item["body"]
                row={n:v for n,v in item["body_weights"].items() if (b:=RIG.data.bones.get(n)) and b.use_deform}
                probes=tuple(row)
                tf=np.array([np.asarray(RIG.pose.bones[n].matrix@RIG.data.bones[n].matrix_local.inverted()) for n in probes])
                coeff=np.array([row[n] for n in probes])
                matrix=(tf*coeff[:,None,None]).sum(axis=0)/coeff.sum()
                p=np.asarray(BODY.data.vertices[i].co)
                predicted=matrix[:3,:3]@p+matrix[:3,3]
                j=item["near_cloth"][0]["id"]
                raw[side].append({"body":i,"cloth":j,"gap_m":(actual[i]-garment[j]).tolist(),
                                  "existing_morph_delta_m":(actual[i]-predicted).tolist()})
        result[f]=raw
    return result


def main():
    locals=representative_ids()
    report={"bind_correspondence":locals,"contributions":contributions(locals)}
    (OUT/"seam_evidence.json").write_text(json.dumps(report,indent=2))
    print("R6 seam samples",[(s,[r["body"] for r in rows]) for s,rows in locals.items()],flush=True)


if __name__=="__main__":
    main()

