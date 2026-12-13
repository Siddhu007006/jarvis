"""Use the BP8 cases as frozen replay evidence and screen new requested endpoints."""
import collections
import json
import random
import runpy
import sys
import time
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PROJECT=ROOT.parents[1]
HISTORY=PROJECT/"verification"/"historical"/"BP8"
SUITE=PROJECT.parent/"BP8_20261207T083525389Z"/"audit_bp8.py"
sys.dont_write_bytecode = True
sys.path.insert(0,str(ROOT/"movement_lab"))
from black_prince_movement_lab.generalized import Controller
from black_prince_movement_lab.motor_contract import Command
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.scenarios import presets, command_for

sys.argv += ["--",str(HISTORY),"diagnostic_import"]
original = runpy.run_path(str(SUITE))
Metrics=original["Metrics"]
cases=json.loads((ROOT/"movement_lab"/"clips.json").read_text(encoding="utf-8"))["catalog"]
historic={x["id"]:x for x in json.loads((HISTORY/"automated_qualification.json").read_text(encoding="utf-8"))["cases"]}
m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
ctl=Controller(m)
metrics=Metrics(m.rig,m.body,m.cloth)


def status(probe, result, recipe):
    worst = max([d for _,_,d in probe["intersections"]]+[0])
    seam = max([g[0] for g in probe["seam_opening_mm_and_arm_elevation"].values() if g[1]>-.05]+[0])
    failed = []
    if result["status"] not in {"REACHED"}:
        failed.append(result["status"])
    if worst > 3:
        failed.append("BP8 mesh intrusion exceeds 3 mm")
    if seam > 8:
        failed.append("BP8 raised-arm seam exceeds 8 mm")
    if probe["target_gap_mm"] is not None and probe["target_gap_mm"]>5:
        failed.append("BP8 pad gap exceeds 5 mm")
    if probe["severe_edges"]>=5:
        failed.append("BP8 severe edge count is 5 or more")
    return ("FAIL",failed) if failed else ("APPROXIMATED" if recipe in {"approx","contact"} else "ENDPOINT_PASS",[])


def exam(case):
    before = historic[case["id"]]
    row={"id":case["id"],"historical":before["verdict"],"start":case["start"],"peak":case["peak"]}
    if case["reference"]:
        return {**row,"screen":"AUTHORED_REPLAY","reason":"Exact original R6 playback verified separately"}
    if case["profile"]=="unsupported":
        return {**row,"screen":"UNSUPPORTED","reason":before["reason"]}
    cfg=case["waypoints"][-1]
    contacts=case.get("contact")
    pinches={}
    both="none"
    if contacts:
        tokens=contacts.split(":")
        if tokens[0] in ("L","R") and tokens[1]=="thumb":
            pinches[tokens[0]]=tokens[2]
        elif tokens[0]=="B" and tokens[1] in ("index","palms"):
            both=tokens[1]
    ctl.reset_state()
    result=ctl.execute(Command(joints=cfg,pinches=pinches,bilateral_contact=both))
    probe=metrics.geometry(m.rig,case,True)
    verdict, reasons=status(probe,result,case["profile"])
    return {**row,"screen":verdict,"flags":reasons,"controller_status":result["status"],"peak_mesh":probe}


screened=[]
for i,c in enumerate(cases,1):
    screened.append(exam(c))
    if i%25==0:
        print("M1_BP8_ENDPOINT",i,collections.Counter(r["screen"] for r in screened),flush=True)
assert len(screened)==294
rng=random.Random(41357)
novel=[]
for i in range(16):
    angle={s:{"abd":rng.uniform(65,117),"flex":rng.uniform(5,56),"horiz":rng.uniform(-10,11),
              "elbow":rng.uniform(14,65),"roll":rng.uniform(-21,20)} for s in ("L","R")}
    ctl.reset_state()
    result=ctl.execute(Command(joints=angle))
    novel.append({"id":f"unseen-{i+1:02}","request":angle,"status":result["status"],
                  "collision_mm":result["collisions_mm"],"accepted_fraction":result["accepted_fraction"],
                  "corrective_mm":result["corrective_mm"]})

manual_cases={}
for case_id,(label,*_) in presets().items():
    start=time.perf_counter()
    request=command_for(ctl,case_id)
    result=ctl.execute(request)
    if case_id.startswith("guard."):
        intended=("LIMITED","BLOCKED") if case_id in {"guard.skirt","guard.rear","guard.intersect"} else ("REACHED","LIMITED","BLOCKED")
    elif case_id=="target.outside":
        intended=("UNREACHABLE",)
    else:
        intended=("REACHED",)
    ok = result["status"] in intended
    if case_id=="guard.intersect":
        ok = ok and result["collisions_mm"]["hands"]<=3 and any("hands" in n for n in result["notes"])
    seam = None
    if case_id.startswith("shoulder."):
        from black_prince_movement_lab.motion import PAIRS
        skin,cloth=ctl.geometry.evaluated()
        seam=max(float(np.linalg.norm(skin[i]-cloth[j]))*1000 for s in ("L","R") for i,j in PAIRS[s][:3])
        ok = ok and seam<=8
    manual_cases[case_id]={"label":label,"automatic":"PASS" if ok else "FAIL",
                           "armhole_landmark_gap_mm":seam,"observed":result,"seconds":round(time.perf_counter()-start,3)}
    print("M1_PRESET",case_id,manual_cases[case_id]["automatic"],result["status"],flush=True)

out=ROOT/"verification"
(out/"qualification.json").write_text(json.dumps({
 "scope":"Candidate endpoint screening. Prior full frame geometry evidence is retained for the original BP8 keys.",
 "bp8_screen_counts":dict(collections.Counter(x["screen"] for x in screened)),
 "bp8_cases":screened,"novel_seed":41357,"novel":novel,"m1_presets":manual_cases,
 "m1_preset_counts":dict(collections.Counter(x["automatic"] for x in manual_cases.values())),
},indent=2),encoding="utf-8")
manual = out/"owner"/"manual_m1_1.json"
owner = json.loads(manual.read_text(encoding="utf-8")) if manual.exists() else {
    "origin":"M1.1 owner review is pending","results":{}}
for case in manual_cases:
    owner["results"].setdefault(case,{"verdict":"NOT TESTED"})
manual.write_text(json.dumps(owner,indent=2),encoding="utf-8")
readiness={}
for case,value in manual_cases.items():
    verdict=owner["results"][case]["verdict"]
    readiness[case]={"label":value["label"],"automated":value["automatic"],"owner":verdict,
                     "qualified":value["automatic"]=="PASS" and verdict=="PASS"}
(out/"owner"/"m1_1_readiness.json").write_text(json.dumps(readiness,indent=2),encoding="utf-8")
print("M1_SCREEN_FINISHED",dict(collections.Counter(x["screen"] for x in screened)),
      dict(collections.Counter(x["automatic"] for x in manual_cases.values())),flush=True)
