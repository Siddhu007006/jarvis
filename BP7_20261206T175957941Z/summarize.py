"""Compare reopened Blender validation and produce compact BP7 measures."""
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

OUT=Path(__file__).resolve().parent
LABEL=sys.argv[1] if len(sys.argv)>1 else "r3"


def read(name):
    return json.loads((OUT/name).read_text(encoding="utf-8"))


def norm_angle(a,b):
    a,b=np.array(a),np.array(b)
    dot=abs(float(a@b))/(np.linalg.norm(a)*np.linalg.norm(b))
    return math.degrees(2*math.acos(min(1.,dot)))


def compare_motion(rows):
    result={}
    for name,low,high,sides in (("wave_left",73,109,"L"),("wave_right",145,181,"R"),("clap",217,253,"LR")):
        first=rows[low-1]
        part=rows[low-1:high]
        drift={s:max(norm_angle(first["pose"][s]["arm_Upper"]["q"],r["pose"][s]["arm_Upper"]["q"]) for r in part) for s in sides}
        path={s:{"minimum_x":min(r["pose"][s]["hand"]["head"][0] for r in part),
                 "maximum_x":max(r["pose"][s]["hand"]["head"][0] for r in part),
                 "peak_wrist_bend_deg":max(r["pose"][s]["wrist_bend_deg"] for r in part)} for s in sides}
        result[name]={"max_humerus_delta_deg":drift,"path":path}
    result["transition_max_step_deg"]={kind: max(r["step_deg"][side][kind] for r in rows[1:] for side in "LR")
                                       for kind in ("arm_Upper","arm_Lower","hand")}
    result["clap_transition_max_step_deg"]={kind: max(r["step_deg"][side][kind] for r in rows[199:283] for side in "LR")
                                           for kind in ("arm_Upper","arm_Lower","hand")}
    return result


def totals(rows):
    def states(part):
        return {name:{
            "added_frames":sum(r["collisions"][name]["pairs_above_neutral"]>0 for r in part),
            "peak_added_pairs":max(r["collisions"][name]["pairs_above_neutral"] for r in part),
            "peak_signed_depth_proxy_mm":max(r["collisions"][name]["peak_signed_depth_proxy_mm"] for r in part)
            } for name in ("body_self","body_clothing","body_hair")}
    return {"collision_timeline":states(rows),"collision_clap_and_prayer":states(rows[216:265]),
            "collision_entries_clap_prayer_peak":max(r["left_right_arm_pairs"] for r in rows[216:265]),
            "severe_elbow_frame_count":sum(any(r["edge"]["body"][f"elbow_{s}"]["severe"] for s in "LR") for r in rows),
            "peak_elbow_stretch_ratio":max(r["edge"]["body"][f"elbow_{s}"]["max"] for r in rows for s in "LR"),
            "peak_shoulder_log_energy":max(sum(r["edge"]["body"][f"shoulder_{s}"]["log_energy"] for s in "LR") for r in rows),
            "contact_poses":{str(f):rows[f-1]["palms"] for f in (229,253,265)},
            "motion":compare_motion(rows)}


def comparisons(source,candidate):
    preservation={}
    for place in ("neutral","end"):
        with np.load(OUT/f"{place}_source.npz") as a, np.load(OUT/f"{place}_{LABEL}.npz") as b:
            preservation[place]={k:float(np.linalg.norm(a[k]-b[k],axis=1).max()) for k in a.files}
    preservation["cinema"]={}
    for f in (283,301):
        reference, after=source[f-1], candidate[f-1]
        preservation["cinema"][f]={"max_head_tail_delta_m":max(float(np.linalg.norm(np.array(reference["pose"][s][b][p])-
                                                   np.array(after["pose"][s][b][p]))) for p in ("head","tail") for s in "LR"
                                                   for b in ("shoulder","arm_Upper","arm_Lower","hand")),
                                "max_rotation_delta_deg":max(norm_angle(reference["pose"][s][b]["q"],after["pose"][s][b]["q"])
                                                            for s in "LR" for b in ("shoulder","arm_Upper","arm_Lower","hand"))}
    preservation["manifests_equal"] = read(f"manifest_{LABEL}.json")["source_equivalence"]
    return preservation


def sheet():
    views=("037_front","037_three_quarter","073_three_quarter","229_front",
           "229_side","229_three_quarter","283_front","283_three_quarter")
    w,h=278,254
    board=Image.new("RGB",(w*4,h*4),(25,25,29))
    for j,label in enumerate(("source",LABEL)):
        for i,key in enumerate(views):
            tile=Image.open(OUT/"renders"/label/f"{key}.png").convert("RGB")
            tile=tile.crop((110,25,890,682))
            tile.thumbnail((w,h-20))
            x,y=(i%4)*w,(2*j+i//4)*h
            board.paste(tile,(x+(w-tile.width)//2,y+20))
            ImageDraw.Draw(board).text((x+4,y+4),label+" "+key,fill="white")
    board.save(OUT/f"{LABEL}_comparison.png")


reference=read("audit_source.json")["rows"]
reconstruction=read(f"audit_{LABEL}.json")["rows"]
if [r["frame"] for r in reference]!=list(range(1,338)) or [r["frame"] for r in reconstruction]!=list(range(1,338)):
    raise ValueError("A full 337-frame audit is required")
summary={"source":totals(reference),"candidate":totals(reconstruction),
         "preservation":comparisons(reference,reconstruction)}
for label,rows in (("source",reference),("candidate",reconstruction)):
    summary[label]["critical_pose_strain"]={f:{k:rows[f-1]["edge"]["body"][k] for k in ("shoulder_L","shoulder_R","elbow_L","elbow_R")}
                                            for f in (37,73,85,157,229,253,265,283)}
(OUT/f"summary_{LABEL}.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
sheet()

