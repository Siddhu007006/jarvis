"""Localize automated failure witnesses and measure compound contact targets."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

OUT=Path(sys.argv[sys.argv.index("--")+1])
sys.dont_write_bytecode=True
sys.path.insert(0,str(OUT))
from audit_bp8 import D, Metrics, objects, at, readco, DIGITS

AUTO=json.loads((OUT/"automated_qualification.json").read_text())
PLAN={c["id"]:c for c in D["catalog"]}
bpy.ops.wm.open_mainfile(filepath=str(OUT/D["master"]),use_scripts=False)
rig,body,cloth=objects()
m=Metrics(rig,body,cloth)


def dominant(obj):
    names=[g.name for g in obj.vertex_groups]
    return np.array([names[max(v.groups,key=lambda g:g.weight).group] if v.groups else "" for v in obj.data.vertices])


bone_weights={"body":dominant(body),"cloth":dominant(cloth)}


def crossing(case,frame,name):
    parts=next(((a,b) for kind,a,b in m.tests if kind==name),None)
    if parts is None:
        return None
    at(frame)
    dg=bpy.context.evaluated_depsgraph_get()
    vals={"body":readco(body.evaluated_get(dg).data.vertices),"cloth":readco(cloth.evaluated_get(dg).data.vertices)}
    a,b=(m.parts[p] for p in parts)
    objs=("body","cloth" if parts[1]=="cloth1" else "body")
    coords=[vals[o] for o in objs]
    a.update(coords[0]); b.update(coords[1])
    aa,bb=a.bvh(),b.bvh()
    hits=aa.overlap(bb)
    if not hits:
        return None
    ma,mb=sorted({i for i,_ in hits}),sorted({j for _,j in hits})
    highest=-1.
    witness=None
    for src,target,source_tree,ids in ((0,1,bb,ma[:14]),(1,0,aa,mb[:14])):
        source_part,target_part=(a,b) if src==0 else (b,a)
        flat=source_part.faces[ids].ravel()
        for i in flat[::2]:
            w=Vector(coords[src][i])
            nearest,normal,face,distance=source_tree.find_nearest(w,.022)
            if nearest is None or (w-nearest).dot(normal)>=-1e-6 or distance<=highest:
                continue
            highest=distance
            tags=bone_weights[objs[target]][target_part.faces[face]]
            witness={"sampled_depth_mm":float(distance*1000),"source_vertex":int(i),
                     "source_mesh":body.name if objs[src]=="body" else cloth.name,
                     "source_dominant_bone":str(bone_weights[objs[src]][i]),
                     "target_face_vertices":[int(v) for v in target_part.faces[face]],
                     "target_vertex_bones":[str(t) for t in tags]}
    return witness


def main():
    counts={}
    evidence={}
    for case in AUTO["cases"]:
        if case["verdict"]!="FAIL":
            continue
        region=case["witness_joint"]
        frame=case["witness_frame"]
        result=crossing(case,frame,region)
        if result:
            case["exact_geometry_witness"]=result
        else:
            if "seam" in case["reason"]:
                s=region[0]
                case["exact_geometry_witness"]={"bone":f"arm_Upper_{s}","region":"front armhole"}
            elif "strain" in case["reason"] or "compression" in case["reason"]:
                measured=case["endpoint"] if case["endpoint"]["frame"]==frame else case["strain_witness"]
                case["exact_geometry_witness"]={k:measured[k] for k in
                                                 ("frame","worst_edge","worst_group","max_edge_ratio","min_edge_ratio")}
            else:
                case["exact_geometry_witness"]={"target_surface_pair":region}
        evidence[case["id"]]={"frame":frame,"probe":region,"geometry":case["exact_geometry_witness"]}
    compound={}
    for c in D["catalog"]:
        names=[]
        if c["title"]=="Tripod grip":
            names=[f"{c['side']}:thumb:{d}" for d in ("index","middle")]
        elif c["title"]=="Two-hand heart":
            names=["B:index","B:thumb"]
        if names:
            at(c["peak"])
            dg=bpy.context.evaluated_depsgraph_get()
            x=readco(body.evaluated_get(dg).data.vertices)
            distances={k:m.surface_gap(x,k) for k in names}
            compound[c["id"]]={"frame":c["peak"],"gaps_mm":distances}
    (OUT/"exact_failure_witnesses.json").write_text(json.dumps(evidence,indent=2))
    (OUT/"compound_contacts.json").write_text(json.dumps(compound,indent=2))
    local={}
    for c in D["catalog"]:
        if c["category"] not in {"left_fingers","right_fingers","gestures","wrists"}:
            continue
        at(c["peak"])
        dg=bpy.context.evaluated_depsgraph_get()
        x=readco(body.evaluated_get(dg).data.vertices)
        name=c["title"].split()[0].lower()
        stems=((name,) if name in DIGITS and c["category"].endswith("fingers")
               else ("hand","arm_LowerS") if c["category"]=="wrists" else DIGITS+("hand",))
        mask=np.char.startswith(m.edge_labels,stems[0])
        for s in stems[1:]:
            mask|=np.char.startswith(m.edge_labels,s)
        mask&=np.char.endswith(m.edge_labels,"_"+c["side"])
        ids=m.edges[mask]
        ratios=np.linalg.norm(x[ids[:,0]]-x[ids[:,1]],axis=1)/m.length[mask]
        local[c["id"]]={"frame":c["peak"],"scope":list(stems),
                       "severe_focal_edges":int(((ratios>4)|(ratios<.22)).sum()),
                       "maximum_focal_ratio":float(ratios.max()) if ratios.size else None}
    (OUT/"focal_joint_checks.json").write_text(json.dumps(local,indent=2))

    # Use the verified R5/R6 pad triangle selector for the replayed authored
    # clap and prayer. These are observations of the copied motion itself.
    baseline=OUT.parent/"BP7_20261206T175957941Z"
    build=json.loads((baseline/"build_r4.json").read_text())
    pads=build["clap"]["pad_vertices"]
    body.data.calc_loop_triangles()
    triangles=np.array([list(t.vertices) for t in body.data.loop_triangles])
    original_strip={}
    for c in D["catalog"]:
        if c["title"] not in {"Chest-level clap","Prayer"}:
            continue
        original_strip[c["id"]]={}
        for source_frame in ((217,229,241,253) if c["title"]=="Chest-level clap" else (265,)):
            frame=c["start"]+8+source_frame-c["reference"][0]
            at(frame)
            dg=bpy.context.evaluated_depsgraph_get()
            x=readco(body.evaluated_get(dg).data.vertices)
            patches={}
            from mathutils.bvhtree import BVHTree
            for s,ids in pads.items():
                tri=triangles[np.sum(np.isin(triangles,ids),axis=1)>=2]
                v=x[tri]
                n=np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0])
                normal=n.sum(axis=0)
                normal/=np.linalg.norm(normal)
                area=np.linalg.norm(n,axis=1)*.5
                patches[s]=(v.mean(axis=1),area,normal,BVHTree.FromPolygons(x.tolist(),tri.tolist(),all_triangles=True))
            record={"frame":frame,"pads":{}}
            for s,o in (("L","R"),("R","L")):
                centers,area,n,_=patches[s]
                hit=[patches[o][3].find_nearest(Vector(p)) for p in centers]
                dist=np.array([a[3] for a in hit])
                opposed=np.array([float(np.dot(a[1],n))<-.66 for a in hit])
                record["pads"][s]={"minimum_gap_mm":float(dist.min()*1000),
                                   "area_within_3mm_and_opposed":float(area[(dist<.003)&opposed].sum()/area.sum())}
            original_strip[c["id"]][source_frame]=record
    (OUT/"authored_pad_contact.json").write_text(json.dumps(original_strip,indent=2))
    neutral={}
    for c in D["catalog"]:
        snapshots=[]
        for frame in (c["start"],c["end"]):
            at(frame)
            dg=bpy.context.evaluated_depsgraph_get()
            snapshots.append([readco(obj.evaluated_get(dg).data.vertices).copy() for obj in (body,cloth)])
        neutral[c["id"]]=max(float(np.linalg.norm(before-after,axis=1).max())
                            for before,after in zip(*snapshots))
    (OUT/"neutral_returns.json").write_text(json.dumps({"clips":len(neutral),"max_vertex_delta_m":max(neutral.values()),
                                                       "cases":neutral},indent=2))
    print("BP8 localized",len(evidence),"compound contacts",len(compound),"neutral peak delta",max(neutral.values()))


if __name__=="__main__":
    main()

