"""Verify released model hashes, scope, test evidence and final Movement Lab package."""
import collections
import hashlib
import json
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

stage=Path(__file__).resolve().parents[1]
project=stage.parents[1]
v=stage/"verification"
r=v/"review_release"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


reg=read(v/"regression.json")
binding=read(stage/"movement_lab"/"binding.json")
assert reg["status"]=="PASS" and reg["r6_frames_exact"]==337
assert reg["bp8"]["frames"]==11593 and reg["bp8"]["clips"]==294
assert sha(stage/"BlackPrince_Master.blend")==binding["master"]==reg["master_sha256"]
assert sha(stage/"BlackPrince_MovementLab.blend")==binding["lab"]==reg["lab_sha256"]
for name,digest in reg["protected_files"].items():
    assert sha(project/name)==sha(project/"backups"/"M1.1-B_before"/name)==digest
p=stage/"movement_lab"/"black_prince_movement_lab"
assert sha(p/"motor_contract.py")==sha(project/"staging/M1.1/movement_lab/black_prince_movement_lab/motor_contract.py")
assert not (p/"structural_shoulder.py").exists() and not (p/"shoulder.py").exists()
assert {f.name for f in stage.glob("*.blend")}=={"BlackPrince_Master.blend","BlackPrince_MovementLab.blend"}
with zipfile.ZipFile(stage/"movement_lab"/"BlackPrince_MovementLab.zip") as archive:
    assert archive.testzip() is None
    assert all(archive.read(name)==(stage/"movement_lab"/name).read_bytes() for name in archive.namelist())
syntax=list(stage.rglob("*.py"))
for source in syntax:
    compile(source.read_bytes(),str(source),"exec")

native=read(v/"native_distal.json")
assert native["success"] and native["native"] and native["asset_saved_unchanged"] and all(native["checks"].values())
motion=read(v/"motion_verification.json")
assert motion["continuous_pose_count"]==2430 and len(motion["cases"])==30
assert len(motion["novel"])==32 and all(x["status"]=="REACHED" for x in motion["novel"])
assert all(x["reachable"]<.01<x["unreachable"] for x in motion["wrist_targets"].values())
assert motion["peak_angle_error_deg"]<.15
profile=read(v/"twist_profile.json")
assert len(profile["cases"])==24 and profile["monotonic_checks"]==24
bp8=read(v/"bp8_distal_screen.json")
assert len(bp8["distal_only"])==44
assert bp8["historical_totals"]=={"APPROXIMATED":29,"FAIL":253,"PASS":10,"UNSUPPORTED":2}
assert len(bp8["deferred_or_out_of_scope_shoulder_cases"])==40
owner=read(v/"owner"/"distal_manual.json")
assert len(owner["results"])==33 and all(x["verdict"]=="NOT TESTED" for x in owner["results"].values())
samples=collections.Counter()
maximum=0.
with (v/"continuous_motion_samples.jsonl").open(encoding="utf-8") as f:
    for line in f:
        d=json.loads(line)
        key=f"{d['scenario']}:{d['side']}"
        assert d["sample"]==samples[key]
        samples[key]+=1
        maximum=max(maximum,d["largest_angle_error_deg"])
assert dict(samples)=={k:x["samples"] for k,x in motion["cases"].items()}

for clip in ("elbow_raise","forearm_roll","wrist_combined"):
    for side in ("raw","corrected"):
        assert len(list((r/f"{clip}_{side}").glob("*.png")))==81
    assert (r/f"{clip}_comparison.mp4").stat().st_size>2000
views=("front","rear","side","3q")
for side,pose in (("L","elbow_peak"),("R","elbow_peak"),("L","supinated"),("R","wrist_combined")):
    board=Image.new("RGB",(1120,564),(33,36,41))
    pen=ImageDraw.Draw(board)
    for y,name in enumerate(("raw","corrected")):
        for x,view in enumerate(views):
            with Image.open(r/f"{side}_{pose}_{name}_{view}.png") as source:
                tile=source.convert("RGB")
            tile.thumbnail((270,251))
            pen.text((x*280+4,y*282+4),f"{side} {pose} / {name} / {view}",fill="white")
            board.paste(tile,(x*280+(280-tile.width)//2,y*282+21))
    board.save(r/f"{side}_{pose}_comparison.jpg",quality=90)
findings={k:row["geometry_screen"] for k,row in motion["cases"].items()}
summary={"status":"PASS - delivery integrity and exercised controls",
         "verified_protected_files":len(reg["protected_files"]),"python_syntax_files":len(syntax),
         "native_blender_checks":len(native["checks"]),"motion_samples":sum(samples.values()),
         "angle_error_max_deg":maximum,"distal_geometry_screen":dict(collections.Counter(findings.values())),
         "geometry_cases_requiring_review":[k for k,state in findings.items() if state=="REVIEW"],
         "owner_scenarios_pending":len(owner["results"]),"twist_profiles_passing":profile["monotonic_checks"],
         "full_visual_qualification":"PENDING"}
(v/"delivery_checks.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
print("M1B_DELIVERY",json.dumps(summary))
