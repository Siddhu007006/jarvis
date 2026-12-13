"""Audit BP8 playback frames against baked channels, evaluated mesh and anatomical probes."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT=Path(sys.argv[sys.argv.index("--")+1]).resolve()
MODE=sys.argv[sys.argv.index("--")+2]
D=json.loads((OUT/"clips.json").read_text())
sys.dont_write_bytecode=True
sys.path.insert(0,str(OUT))
from black_prince_movement_lab.motion import DIGITS, SIDES, readco, PAIRS

DATA=np.load(OUT/"baked_channels.npz")
NAMES=DATA["bone_names"].tolist()
KEYS=DATA["key_names"].tolist()
EXPECTED=DATA["quaternions"]
CORR=DATA["weights"]
THRESHOLD=3.0


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def objects():
    return bpy.data.objects["Armature"],bpy.data.objects["body"],bpy.data.objects["cloth1"]


def at(frame):
    bpy.context.scene.frame_set(frame)
    bpy.context.view_layer.update()


def observed(rig,body,index):
    bones=np.array([tuple(rig.pose.bones[n].rotation_quaternion) for n in NAMES],dtype=np.float32)
    norms=np.linalg.norm(bones,axis=1)
    test=EXPECTED[index]
    # Sign-equivalent quaternion samples must match.
    same=np.minimum(np.linalg.norm(bones-test,axis=1),np.linalg.norm(bones+test,axis=1))
    keys=np.array([body.data.shape_keys.key_blocks[name].value for name in KEYS])
    err=max(float(np.max(same)),float(np.max(np.abs(keys-CORR[index]))))
    if np.any(~np.isfinite(bones)) or np.max(abs(norms-1.))>1e-4 or err>1e-5:
        raise ValueError(f"Saved animation differs from baked channels at frame {index+1}: {err}")
    return err


class Partition:
    def __init__(self,tri):
        self.faces=np.asarray(tri,dtype=int)
        self.ids=self.faces.ravel() if not len(tri) else np.unique(self.faces)
        self.tri=np.searchsorted(self.ids,self.faces).tolist()
        self.points=None
        self.tree=None
        self.extent=None

    def update(self,x):
        self.points=x[self.ids]
        self.tree=None
        self.extent=(self.points.min(axis=0),self.points.max(axis=0)) if len(self.ids) else None

    def bvh(self):
        if self.tree is None:
            self.tree=BVHTree.FromPolygons(self.points.tolist(),self.tri,all_triangles=True)
        return self.tree


def intersects(a,b,qa,qb):
    if a.extent is None or b.extent is None or np.any(a.extent[0]>b.extent[1]) or np.any(b.extent[0]>a.extent[1]):
        return 0,0.
    aa,bb=a.bvh(),b.bvh()
    hits=aa.overlap(bb)
    if not hits:
        return 0,0.
    pain=0.
    ai=sorted({i for i,_ in hits})[:14]
    bi=sorted({j for _,j in hits})[:14]
    for point,other in ((qa[a.faces[ai]].reshape(-1,3),bb),(qb[b.faces[bi]].reshape(-1,3),aa)):
        for xi in point[::2]:
            x=Vector(xi)
            p,n,_,d=other.find_nearest(x,.022)
            if p is not None and (x-p).dot(n)<-1e-6:
                pain=max(pain,d)
    return len(hits),1000*pain


class Metrics:
    def __init__(self,rig,body,cloth):
        self.body=body; self.cloth=cloth
        m=body.data; m.calc_loop_triangles(); cloth.data.calc_loop_triangles()
        t=np.array([tuple(f.vertices) for f in m.loop_triangles])
        tc=np.array([tuple(f.vertices) for f in cloth.data.loop_triangles])
        bind=readco(m.vertices).copy()
        cloth_bind=readco(cloth.data.vertices)
        vg=[g.name for g in body.vertex_groups]
        all_weights=[[(vg[g.group],float(g.weight)) for g in v.groups] for v in m.vertices]
        maximum=np.array([max((w for _,w in vv),default=0.) for vv in all_weights])
        dominant=np.array([max(vv,key=lambda p:p[1])[0] if vv else "" for vv in all_weights])
        upper_prefix=("arm_","hand","index","middle","ring","little","thumb")
        limb=[]
        for side in SIDES:
            limb.append(np.array([sum(w for n,w in v if n.endswith("_"+side) and n.startswith(upper_prefix)) for v in all_weights]))
        combined=np.maximum(*limb)
        torso=(combined<.15)&(bind[:,2]>.89)
        self.parts={"body/torso_head":Partition(t[torso[t].all(axis=1)]),
                    "cloth1":Partition(tc[(cloth_bind[:,2][tc]>.84).any(axis=1)])}
        self.tips={}
        for j,side in enumerate(SIDES):
            ids=(limb[j]> .73)
            self.parts[side+" arm"]=Partition(t[ids[t].all(axis=1)])
            for digit in DIGITS:
                finger=np.char.startswith(dominant,digit)&np.char.endswith(dominant,"_"+side)
                self.parts[f"{side} {digit}"]=Partition(t[finger[t].all(axis=1)])
                pb=rig.pose.bones[f"{digit}3_{side}"]
                axis=np.asarray((pb.bone.tail_local-pb.bone.head_local).normalized())
                h=np.asarray(pb.bone.head_local)
                distal=(bind-h)@axis
                palmar=(bind-h)[:,2]
                mask=(dominant==pb.name)&(distal>pb.length*.62)&(palmar<.004)
                ids=np.flatnonzero(mask)
                self.tips[side,digit]=ids if len(ids) else np.flatnonzero(dominant==pb.name)
            hand=(dominant==f"hand_{side}")&(maximum>.45)&(bind[:,2]<rig.data.bones[f"hand_{side}"].head_local.z)
            self.tips[side,"palms"]=np.flatnonzero(hand)
        edges=np.array([tuple(e.vertices) for e in m.edges])
        length=np.linalg.norm(bind[edges[:,0]]-bind[edges[:,1]],axis=1)
        active=(combined[edges].max(axis=1)>.3)&(length>.0001)
        self.edges=edges[active]
        self.length=length[active]
        self.edge_labels=dominant[self.edges[:,0]]
        self.tests=[("body crosses midline","L arm","R arm"),("left arm/body","L arm","body/torso_head"),
                    ("right arm/body","R arm","body/torso_head"),("left arm/clothing","L arm","cloth1"),
                    ("right arm/clothing","R arm","cloth1")]
        for side in SIDES:
            for i,digit in enumerate(DIGITS):
                for other in DIGITS[i+1:]:
                    self.tests.append((f"{side} {digit} / {other}",f"{side} {digit}",f"{side} {other}"))

    def surface_gap(self,x,contact):
        if not contact:
            return None
        data=contact.split(":")
        if data[0]=="B":
            a,b=(x[self.tips[s,data[1]]] for s in SIDES)
        else:
            a,b=(x[self.tips[data[0],d]] for d in data[1:])
        if not len(a) or not len(b):
            return None
        return float(np.min(np.linalg.norm(a[:,None,:]-b[None,:,:],axis=2))*1000)

    def grip(self,x,goal,side):
        if goal is None:
            return None
        tips=[x[self.tips[side,d]] for d in DIGITS]
        values={}
        for d,v in zip(DIGITS,tips):
            if len(v)==0:
                continue
            ray=v-np.array(goal["center"])
            if goal["kind"]=="Spherical grip":
                dst=np.linalg.norm(ray,axis=1)-goal["size"][0]
            elif goal["kind"]=="Typing key plane":
                dist=np.abs(ray)-np.array(goal["size"])
                dst=np.linalg.norm(np.maximum(0,dist),axis=1)+np.minimum(0,dist.max(axis=1))
            else:
                axial=ray@goal["axis"]
                ds=np.stack((np.linalg.norm(ray-axial[:,None]*goal["axis"],axis=1)-goal["size"][0],
                             np.abs(axial)-goal["size"][2]),axis=1)
                dst=np.linalg.norm(np.maximum(0,ds),axis=1)+np.minimum(0,ds.max(axis=1))
            values[d]={"closest_surface_mm":round(float(np.min(np.abs(dst))*1000),3),
                       "deepest_inside_mm":round(float(max(0,-dst.min())*1000),3)}
        return values

    def geometry(self,rig,case,full):
        dg=bpy.context.evaluated_depsgraph_get()
        x=readco(self.body.evaluated_get(dg).data.vertices)
        c=readco(self.cloth.evaluated_get(dg).data.vertices)
        if not np.isfinite(x).all() or not np.isfinite(c).all():
            raise ValueError("Non-finite evaluated geometry")
        ratio=np.linalg.norm(x[self.edges[:,0]]-x[self.edges[:,1]],axis=1)/self.length
        severe=(ratio>4)|(ratio<.22)
        worst=np.argmax(np.abs(np.log(np.maximum(1e-8,ratio))))
        press=[]
        for name,a,b in self.tests:
            # Reuse compact per-frame partitions for independent finger, torso
            # and garment collision classes. No triangle count is a depth.
            first,other=self.parts[a],self.parts[b]
            if first.points is None:
                first.update(x)
            if other.points is None:
                other.update(c if b=="cloth1" else x)
            count,depth=intersects(first,other,x,c if b=="cloth1" else x)
            if count:
                press.append((name,count,round(depth,3)))
        for part in self.parts.values():
            part.points=None
            part.tree=None
        pose_gaps={}
        for s in SIDES:
            ref=rig.pose.bones[f"arm_Upper_{s}"]
            posed=(ref.tail-ref.head).normalized().z
            i,j=PAIRS[s][2]
            pose_gaps[s]=[round(float((x[i,2]-c[j,2])*1000),3),round(float(posed),3)]
        gap=self.surface_gap(x,case["contact"])
        out={"max_edge_ratio":round(float(ratio.max()),3),"min_edge_ratio":round(float(ratio.min()),3),
             "severe_edges":int(severe.sum()),"worst_edge":self.edges[worst].tolist(),"worst_group":str(self.edge_labels[worst]),
             "seam_opening_mm_and_arm_elevation":pose_gaps,"intersections":press,
             "target_gap_mm":round(gap,3) if gap is not None else None}
        if full and case.get("fixture"):
            out["fixture"]=self.grip(x,case["fixture"],case["side"])
        return out


def summarize(case,row,status):
    peak=row["frame"]==case["peak"]
    if peak:
        status["endpoint"]=row
    for name,count,depth in row["intersections"]:
        old=status["max_intersections"].get(name,(0,0.,0))
        if (depth,count)>(old[1],old[0]):
            status["max_intersections"][name]=(count,depth,row["frame"])
    if row["severe_edges"]>status["max_severe_edges"]:
        status["max_severe_edges"]=row["severe_edges"]
        status["strain_witness"]={k:row[k] for k in ("frame","worst_edge","worst_group","max_edge_ratio","min_edge_ratio")}
    for side,(gap,elev) in row["seam_opening_mm_and_arm_elevation"].items():
        if elev>-.05 and gap>status["worst_seam"][0]:
            status["worst_seam"]=(gap,row["frame"],side)


def outcome(case,status):
    anchor=status["endpoint"]
    if case["profile"]=="unsupported":
        return "UNSUPPORTED","No independent palm/metacarpal control on the existing hierarchy",case["peak"],"palm"
    deep=[(g,n,d) for g,n,d in anchor["intersections"] if d>THRESHOLD]
    if deep:
        g,_,d=max(deep,key=lambda p:p[2])
        return "FAIL",f"Endpoint mesh intrusion sample {d:.1f} mm",case["peak"],g
    seam,j,side=status["worst_seam"]
    if seam>8:
        return "FAIL",f"Raised-arm skin/bodice seam opened {seam:.1f} mm",j,side+" armhole"
    if case["contact"] and (anchor["target_gap_mm"] is None or anchor["target_gap_mm"]>5.):
        measured=anchor["target_gap_mm"]
        note="No usable pad samples" if measured is None else f"Endpoint pad gap {measured:.1f} mm exceeds 5 mm diagnostic proximity"
        return "FAIL",note,case["peak"],case["contact"]
    if anchor["severe_edges"]>=5:
        return "FAIL","Multiple incident edges exceed the local stretch/compression bounds",case["peak"],anchor["worst_group"]
    if case["profile"] in {"approx","contact"} or anchor.get("fixture"):
        return "APPROXIMATED","Recipe and technical probes exercised. Anatomical or physical contact fidelity remains limited.",case["peak"],""
    if status["max_severe_edges"]>=5 or any(v[1]>5 for v in status["max_intersections"].values()):
        ref=status.get("strain_witness",{})
        return "APPROXIMATED","Endpoint acceptable under the automated gate. Transition includes a strain or overlap flag.",ref.get("frame",case["peak"]),ref.get("worst_group","")
    return "PASS","Evaluated motion and automated endpoint/transition checks passed",case["peak"],""


def full_audit():
    bpy.ops.wm.open_mainfile(filepath=str(OUT/D["master"]),use_scripts=False)
    rig,body,cloth=objects()
    m=Metrics(rig,body,cloth)
    bone_objs=[rig.pose.bones[name] for name in NAMES]
    ref_lengths=np.array([b.bone.length for b in bone_objs])
    last=None
    evidence=[]
    path=OUT/"frame_audit.jsonl"
    with path.open("w",encoding="utf-8") as dest:
        for case in D["catalog"]:
            status={"max_intersections":{},"max_severe_edges":0,"worst_seam":(0.,0,""),"peak_quaternion_step_deg":0.,"max_bone_length_delta_m":0.}
            first=None
            for frame in range(case["start"],case["end"]+1):
                at(frame)
                err=observed(rig,body,frame-1)
                coords=np.array([list(b.tail-b.head) for b in bone_objs])
                delta=float(np.max(np.abs(np.linalg.norm(coords,axis=1)-ref_lengths)))
                rotation=EXPECTED[frame-1]
                if first is None:
                    first=rotation
                step=0. if last is None else float(np.degrees(2*np.arccos(np.clip(np.einsum("ij,ij->i",last,rotation),-1,1))).max())
                last=rotation
                status["peak_quaternion_step_deg"]=max(step,status["peak_quaternion_step_deg"])
                status["max_bone_length_delta_m"]=max(delta,status["max_bone_length_delta_m"])
                row=m.geometry(rig,case,frame==case["peak"])
                row.update(frame=frame,id=case["id"],channel_error=err,bone_length_delta_m=delta,quaternion_step_deg=step)
                summarize(case,row,status)
                dest.write(json.dumps(row,separators=(",",":"),allow_nan=False)+"\n")
            status["return_neutral_quaternion_deviation"]=float(np.min([np.max(np.linalg.norm(first-last,axis=1)),
                                                                         np.max(np.linalg.norm(first+last,axis=1))]))
            verdict,desc,frame,region=outcome(case,status)
            if status["max_bone_length_delta_m"]>.0002:
                verdict,desc,frame,region="FAIL","Bone length changed more than 0.2 mm",case["peak"],"upper limb"
            status.update(id=case["id"],title=case["title"],side=case["side"],start=case["start"],end=case["end"],
                          verdict=verdict,reason=desc,witness_frame=frame,witness_joint=region)
            evidence.append(status)
            if len(evidence)%25==0:
                print("BP8_AUDIT",len(evidence),case["end"],flush=True)
    report={"asset_sha256":sha(OUT/D["master"]),"total_frames":D["frames"],"counts":{},
            "method":"Evaluated geometry, sampled opposing-surface intrusion, raw BVH pairs, distal mesh-pad distance, fixed seam witnesses and edge strain. Intersection partitions omit blended transition triangles. Frames are integer samples.",
            "cases":evidence}
    for c in evidence:
        r=c["verdict"]; report["counts"][r]=report["counts"].get(r,0)+1
    (OUT/"automated_qualification.json").write_text(json.dumps(report,indent=2))
    print("BP8_AUTOMATED",report["counts"],flush=True)


def reopen():
    results={}
    for sec in D["sections"]:
        path=OUT/sec["file"]
        bpy.ops.wm.open_mainfile(filepath=str(path),use_scripts=False)
        rig,body,_=objects()
        sc=bpy.context.scene
        if (sc.frame_start,sc.frame_end)!=(sec["start"],sec["end"]):
            raise ValueError(f"Incorrect preview span {path.name}")
        maximum=0.
        for f in range(sec["start"],sec["end"]+1):
            at(f)
            maximum=max(maximum,observed(rig,body,f-1))
        results[path.name]={"frames":[sec["start"],sec["end"]],"sha256":sha(path),"max_baked_channel_error":maximum}
        print("BP8_REOPENED",path.name,sec["end"]-sec["start"]+1,flush=True)
    (OUT/"reopened_assets.json").write_text(json.dumps(results,indent=2))


def approved_regression():
    source=Path(D["source_path"])
    bpy.ops.wm.open_mainfile(filepath=str(source),use_scripts=False)
    rig,body,cloth=objects()
    def snapshots():
        result=[]
        for f in range(1,338):
            at(f)
            dg=bpy.context.evaluated_depsgraph_get()
            curves={ob.name:hashlib.sha256(readco(ob.evaluated_get(dg).data.vertices).tobytes()).hexdigest()
                    for ob in bpy.context.scene.objects if ob.type=="MESH" and not ob.name.startswith("BP8 ")}
            pos=np.array([list(row) for b in bpy.data.objects["Armature"].pose.bones for row in b.matrix],dtype=np.float32)
            result.append((curves,hashlib.sha256(pos.tobytes()).hexdigest()))
        return result
    baseline=snapshots()
    historical=source.parent/"trial_inner_support"/source.name
    bpy.ops.wm.open_mainfile(filepath=str(historical),use_scripts=False)
    historical_rows=snapshots()
    historical_eq=[i+1 for i,(a,b) in enumerate(zip(baseline,historical_rows)) if a!=b]
    bpy.ops.wm.open_mainfile(filepath=str(OUT/D["master"]),use_scripts=False)
    scene=bpy.context.scene
    rig,body,cloth=objects()
    # Use Blender’s preserved original R6 actions on the master mesh/rig.
    rig.animation_data.action=bpy.data.actions[D["source_actions"][0]]
    body.data.shape_keys.animation_data.action=bpy.data.actions[D["source_actions"][1]]
    current=snapshots()
    differences=[i+1 for i,(a,b) in enumerate(zip(baseline,current)) if a!=b]
    report={"frames":337,"mismatch_frames_master_original_actions":differences,
            "mismatch_frames_owner_vs_historical_save":historical_eq,
            "owner_source_sha256":sha(source),"historical_sha256":sha(historical),
            "hash_matches_expected":sha(source)==D["source_sha256"]}
    (OUT/"approved_R6_regression.json").write_text(json.dumps(report,indent=2))
    print("R6_REGRESSION",report,flush=True)
    if differences or not report["hash_matches_expected"]:
        raise ValueError("R6 playback or integrity mismatch")


if __name__=="__main__":
    if MODE=="full":
        full_audit()
    elif MODE=="reopen":
        reopen()
    else:
        approved_regression()

