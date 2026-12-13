"""Summarize independently collected R5 evidence and build visual comparisons."""
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

OUT=Path(__file__).resolve().parent
R4=Path(sys.argv[1])
R5=OUT
CANDIDATE_NAME="r5"
SIDES=("L","R")
BONES=("arm_Upper","arm_Lower","hand")
CALL=(217,229,241,253,265)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key(a,k):
    return np.array(a["all_bones"][k])


def rotation(a,b):
    a=np.asarray(a,dtype=float)
    b=np.asarray(b,dtype=float)
    dot=abs(float(a@b))/(np.linalg.norm(a)*np.linalg.norm(b))
    return math.degrees(2*math.acos(min(1.,dot)))


def difference(a,b):
    return float(np.max(np.abs(a-b)))


def angle(a,b,arm,side):
    return rotation(a["arm_pose"][side][arm]["q"],b["arm_pose"][side][arm]["q"])


def scope(r4,r5):
    start,end=200,264
    affected={s for s in r4[0]["all_bones"] if any(
        s in {f"{kind}_{side}" for kind in BONES+("arm_UpperS","arm_LowerS","ArmIK")}
        or s.endswith("_"+side) and s.startswith(("index","middle","little","thumb","ring"))
        for side in SIDES)}
    bone_outside = max(difference(key(a,n),key(b,n)) for a,b in zip(r4,r5) if not start<=a["frame"]<=end
                       for n in a["all_bones"])
    unaffected = max(difference(key(a,n),key(b,n)) for a,b in zip(r4,r5)
                     for n in a["all_bones"].keys()-affected)
    return {"all_pose_channels_outside_edit_max_delta":bone_outside,
            "unrelated_pose_channels_all_frames_max_delta":unaffected,
            "absolute_cinema_r4_joint_positions_max_displacement_m":max(
                difference(key(r4[n-1],f"{arm}_{side}")[:6],key(r5[n-1],f"{arm}_{side}")[:6])
                for n in (283,301) for side in SIDES for arm in BONES),
            "prayer_r4_pose_channels_max_delta":max(difference(key(r4[264],n),key(r5[264],n)) for n in r4[264]["all_bones"])}


def take_clap(rows):
    r={str(f):{k:rows[f-1][k] for k in ("pad_center_m","palms","collision","sternum_height_y_m")
               } for f in CALL}
    # During a clap transition the worst step is measured separately for each joint.
    r["peak_step_deg"]={arm:max(angle(rows[f-2],rows[f-1],arm,side) for f in range(200,266) for side in SIDES)
                        for arm in BONES}
    r["hold_max_humerus_drift_deg"]=(max(angle(rows[216],rows[f-1],"arm_Upper",side)
                                        for f in range(217,254) for side in SIDES))
    r["peak_clap_and_transition_collisions"]={g:{k:max(row["collision"][g][k] for row in rows[199:265])
                       for k in ("pairs","max_sampled_signed_intrusion_mm")} for g in
                       ("left_right_arm","arm_torso","body_clothing","body_hair","same_arm")}
    return r


def elbow_contours(a,b,c,ids):
    actual={}
    for key in ("body_001","body_073","body_085","body_157","body_265","body_283","body_301","body_337"):
        row={}
        for label,array in (("r4",b),("r5",c)):
            distances=np.linalg.norm(array[key][ids]-a[key][ids],axis=1)
            row[label]={"mean_mm":float(np.mean(distances)*1000),"maximum_mm":float(np.max(distances)*1000)}
        actual[key]=row
    return actual


def contact_sheet(case,frames,crop):
    labels=("original","r4","r5")
    poses=tuple((f,v) for f in frames for v in ("front","side","three_quarter"))
    width,height=245,230
    image=Image.new("RGB",(width*len(poses),height*len(labels)),(27,27,32))
    draw=ImageDraw.Draw(image)
    for j,label in enumerate(labels):
        for i,(frame,view) in enumerate(poses):
            root = (R4/"renders"/"r4") if label=="r4" else OUT/"renders"/label
            p=root/f"{frame:03d}_{view}.png"
            tile=Image.open(p).convert("RGB").crop(crop)
            tile.thumbnail((width,height-22))
            x,y=i*width,j*height
            image.paste(tile,(x+(width-tile.width)//2,y+22))
            draw.text((x+6,y+5),f"{label} / {frame:03d} / {view}",fill="white")
    image.save(OUT/f"{case}.png")


def transitions_sheet():
    frames=(208,217,223,229,235,241,247,253,259,265)
    w,h=224,242
    board=Image.new("RGB",(5*w,2*h),(27,27,32))
    labels=ImageDraw.Draw(board)
    root=OUT/"renders"/"r5"
    for i,frame in enumerate(frames):
        path=root/f"{frame:03d}_front.png"
        tile=Image.open(path).convert("RGB").crop((215,183,785,775))
        tile.thumbnail((w,h-20))
        x,y=(i%5)*w,(i//5)*h
        board.paste(tile,(x+(w-tile.width)//2,y+20))
        labels.text((x+6,y+4),f"Frame {frame}",fill="white")
    board.save(OUT/"clap_transitions.png")


def main():
    original=load(OUT/"original_audit.json")
    r4=load(OUT/"r4_audit.json")
    r5=load(R5/f"{CANDIDATE_NAME}_audit.json")
    build=load(OUT/"build.json")
    paths={"original":Path(original["file"]),"r4":Path(r4["file"]),"r5":Path(r5["file"])}
    source_hashes={n:digest(p) for n,p in paths.items()}
    assert source_hashes=={k:build[k+"_sha256"] for k in paths}=={k:v["sha256"] for k,v in (("original",original),("r4",r4),("r5",r5))}
    for d in (original,r4,r5):
        assert [r["frame"] for r in d["rows"]]==list(range(1,338))
    scope_report=scope(r4["rows"],r5["rows"])
    preservation={k:r4["manifest"][k]==r5["manifest"][k] for k in r4["manifest"]}
    with np.load(OUT/"original_vertices.npz") as a,np.load(OUT/"r4_vertices.npz") as b,np.load(R5/f"{CANDIDATE_NAME}_vertices.npz") as c:
        ids=np.asarray(build["elbow"]["bind_elbow_ids"])
        outside=np.ones(len(b["body_001"]),dtype=bool)
        outside[ids]=False
        elbow=elbow_contours(a,b,c,ids)
        outside_delta=max(float(np.max(np.linalg.norm(b[k][outside]-c[k][outside],axis=1))) for k in b.files)
        neutral=float(np.max(np.linalg.norm(b["body_001"]-c["body_001"],axis=1)))
    report={"scope":scope_report,"manifest_preservation":preservation,"neutral_delta_m":neutral,
            "non_elbow_delta_in_reference_poses_m":outside_delta,
            "clap_r4":take_clap(r4["rows"]),"clap_r5":take_clap(r5["rows"]),"elbow_distance_to_original":elbow,
            "file_sha256":source_hashes, "build_clap":build["clap"]}
    (OUT/"verification_summary.json").write_text(json.dumps(report,indent=2))
    assert all(preservation.values()) and max(scope_report.values())<1e-6 and neutral<1e-6 and outside_delta<1e-6
    contact_sheet("clap_comparison",(229,253),(220,142,799,723))
    contact_sheet("elbow_comparison",(73,283),(128,140,878,716))
    transitions_sheet()
    print("PASS: source identity, 337-frame pose scope, neutral, topology, rig mapping, materials and original shape keys")


if __name__=="__main__":
    main()

