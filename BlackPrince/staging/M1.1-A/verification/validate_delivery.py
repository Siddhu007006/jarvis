"""Validate released files, immutable inputs, recorded motions and current package contents."""
import collections
import hashlib
import json
import zipfile
from pathlib import Path

from PIL import Image, ImageChops

stage=Path(__file__).resolve().parents[1]
project=stage.parents[1]
v=stage/"verification"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


record=read(v/"regression.json")
binding=read(stage/"movement_lab"/"binding.json")
assert record["status"]=="PASS"
assert record["r6_frames_exact"]==337
assert record["bp8"]["frames"]==11593 and record["bp8"]["clips"]==294
assert binding["master"]==record["master_sha256"]==sha(stage/"BlackPrince_Master.blend")
assert binding["lab"]==record["lab_sha256"]==sha(stage/"BlackPrince_MovementLab.blend")
backup=project/"backups"/"M1.1-A_before"
for name,expected in record["protected_files"].items():
    assert sha(project/name)==sha(backup/name)==expected
assert sha(backup/"staging/M1.1/BlackPrince_MovementLab.blend1")==record["predecessor_asset_sha256"]
assert sha(project/"staging/M1.1/BlackPrince_MovementLab.blend1")==record["predecessor_asset_sha256"]

with zipfile.ZipFile(stage/"movement_lab"/"BlackPrince_MovementLab.zip") as archive:
    assert archive.testzip() is None
    for name in archive.namelist():
        assert archive.read(name)==(stage/"movement_lab"/name).read_bytes()
scripts=list(stage.rglob("*.py"))
for script in scripts:
    compile(script.read_bytes(),str(script),"exec")
native=read(v/"native_review.json")
assert native["success"] and native["native"] and native["saved_asset_unchanged"]
assert native["checks"]["lowered_side_no_corrective"] and all(native["checks"].values())
current=read(v/"shoulder_release_checks.json")
assert current["samples"]==3513 and len(current["cases"])==11
assert sum(x["larger_deformation_steps"] for x in current["cases"].values())==0
samples=collections.Counter()
low_poses=0
worst_rim=(0.,None)
worst_step=(0.,None)
with (v/"shoulder_release_samples.jsonl").open(encoding="utf-8") as stream:
    for line in stream:
        r=json.loads(line)
        c=r["case"]
        assert r["sample"]==samples[c]
        samples[c]+=1
        if r["max_step_mm"]>worst_step[0]:
            worst_step=(r["max_step_mm"],{"case":c,"sample":r["sample"]})
        for s,p in r["request"].items():
            if p[0]<=75.99:
                low_poses+=1
                assert r["applied"][s]["strength"]==r["applied"][s]["maximum_bind_offset_mm"]==0
            if r["after"][s]["rim_max_mm"]>worst_rim[0]:
                worst_rim=(r["after"][s]["rim_max_mm"],{"case":c,"side":s,"angle":p[0],"sample":r["sample"]})
assert all(count==current["cases"][case]["samples"] for case,count in samples.items())
visible=read(v/"owner"/"shoulder_manual.json")["results"]
assert len(visible)==12 and all(row["verdict"]=="NOT TESTED" for row in visible.values())
rend=v/"review_handoff"
for name in ("forward_skin","lateral_dressed"):
    assert (rend/f"{name}_comparison.mp4").stat().st_size>1000
    for method in ("matched_baseline","corrected"):
        assert len(list((rend/f"{name}_{method}").glob("*.png")))==101
    # The trial's low-angle bulging must be absent from the released video.
    for i in (0,10,20,80,90,100):
        name0=f"{i:03}.png"
        with Image.open(rend/f"{name}_matched_baseline"/name0) as ref, Image.open(rend/f"{name}_corrected"/name0) as corr:
            assert ImageChops.difference(ref.convert("RGB"),corr.convert("RGB")).getbbox() is None,(name,i)
assert len(list(rend.glob("*_comparison.jpg")))==8
result={"status":"PASS", "source_hashes":len(record["protected_files"])+1, "compiled_sources":len(scripts),
        "native_checks":len(native["checks"]),"owner_scenarios_pending":len(visible),
        "motion_samples":current["samples"],"low_side_samples_preserved":low_poses,
        "max_sample_step_mm":worst_step, "remaining_garment_landmark_max_mm":worst_rim,
        "caption":"Automated preservation and motion checks. No owner visual approval recorded."}
(v/"delivery_checks.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
print(json.dumps(result))
