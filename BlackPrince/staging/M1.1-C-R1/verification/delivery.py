"""Record the manual gate and verify preservation of the entire C stage."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
STAGE = HERE.parent


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def sha(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def store(p,data):
    p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


paths = ["AGENTS.md","BlackPrince/DEVELOPMENT.md","BlackPrince/capabilities/phases.json"]
for record in read(HERE/"before.json"):
    path = ROOT/record["path"]
    test = HERE/(path.name+".before") if record["path"] in paths else path
    assert sha(test)==record["sha256"], path

answer=read(HERE/"anatomical_verification.json")
native=read(HERE/"native_anatomy.json")
reopen=read(HERE/"reopen.json")
legacy=read(HERE/"contact_verification.json")
assert answer["rest"]["pass"] and answer["diagnostic"]["pass"]
assert not answer["collision_cases_with_intersection"], answer["collision_cases_with_intersection"]
assert not native["error"] and native["asset_unchanged"] and all(native["checks"].values())
assert reopen["R6_exact_on_both"]==337 and reopen["BP8"]["clips"]==294
assert legacy["counts"].get("FAIL",0)==0
assert sha(STAGE/"BlackPrince_Master.blend")==reopen["binding"]["master"]
assert sha(STAGE/"BlackPrince_MovementLab.blend")==reopen["binding"]["lab"]
registry=ROOT/paths[2]
before=read(HERE/"phases.json.before")
c=next(phase for phase in before["phases"] if phase["id"]=="m1.1-c")
c["owner_verification_status"]="OWNER CONFIRMED COLLISION AVOIDANCE; REJECTED NATURAL POSE GENERATION"
c["approval_status"]="NOT PROMOTED; R1 REVIEW PENDING"
candidate={
    "id":"m1.1-c-r1",
    "body_region_scope":["bilateral upper-limb anatomical pose","palm and finger orientation","body and garment contact"],
    "implementation_status":"STAGED FOR OWNER REVIEW",
    "owner_verification_status":"NOT TESTED",
    "automated_verification_status":{
        "anatomical_cases_meeting_technical_criteria":answer["technical_pose_passes"],
        "anatomical_cases_total":len(answer["cases"]),
        "native_blender_checks":len(native["checks"]),
        "legacy_collision_checks":legacy["counts"],
        "diagnostic_and_rest_passthrough":True,
    },
    "approval_status":"PENDING OWNER; NO PROMOTION",
    "baseline_version":"M1.1-C with verified R6 and M1.1-B character",
    "baseline_sha256":reopen["binding"]["master"],
    "candidate_master_sha256":reopen["binding"]["master"],
    "candidate_lab_sha256":reopen["binding"]["lab"],
    "known_defects":[{"case":r["case"],"status":r["pose_status"]}
                      for r in answer["cases"] if not r["technical_pose_pass"]],
    "accepted_limitations":[],
    "regression_verification_status":"PASS - exact R6 and BP8 replay; original rest preserved",
    "evidence":["staging/M1.1-C-R1/verification/owner_checklist.md","staging/M1.1-C-R1/verification/references.md",
                "staging/M1.1-C-R1/verification/anatomical_verification.json","staging/M1.1-C-R1/verification/native_anatomy.json"]
}
before["phases"].insert(before["phases"].index(c)+1,candidate)
changes = {
   paths[0]:("Use `BlackPrince/staging/M1.1-C` for collision and contact owner review.",
             "The owner confirmed M1.1-C collision avoidance and rejected its anatomical poses. Use `BlackPrince/staging/M1.1-C-R1` for reference-based pose and contact review."),
   paths[1]:("The current owner gate is M1.1-C collision and contact.",
             "The current owner gate is M1.1-C-R1 anatomical pose and contact. The owner confirmed M1.1-C collision avoidance and rejected its poses."),
}
proposed = {}
for name,(old,new) in changes.items():
    path = ROOT/name
    original = (HERE/(path.name+".before")).read_bytes()
    assert old.encode() in original
    new_data = original.replace(old.encode(),new.encode()).replace(b"staging/M1.1-C/README.md",b"staging/M1.1-C-R1/README.md")
    assert path.read_bytes() in (original,new_data),path
    proposed[path]=new_data
expected_registry=(json.dumps(before,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
assert registry.read_bytes() in ((HERE/"phases.json.before").read_bytes(),expected_registry)
for path,content in proposed.items():
    path.write_bytes(content)
registry.write_bytes(expected_registry)
files=list(STAGE.rglob("*.py"))
for path in files:
    ast.parse(path.read_text(encoding="utf-8-sig"),str(path))
git=["git","--no-optional-locks","-c","core.safecrlf=false"]
check=subprocess.run(git+["diff","--check"],cwd=ROOT,text=True,capture_output=True)
status=subprocess.run(git+["status","--porcelain=v1"],cwd=ROOT,check=True,text=True,capture_output=True)
(HERE/"git-after.txt").write_text(status.stdout,encoding="utf-8")
stage={p.relative_to(STAGE).as_posix():sha(p) for p in STAGE.rglob("*") if p.is_file() and p.name!="integrity.json"}
store(HERE/"integrity.json",{"protected_checked":len(read(HERE/"before.json")),"stage_sha256":stage,
      "syntax_files":len(files),"git_diff_check_exit":check.returncode,"git_diff_check_output":check.stdout+check.stderr})
print("R1_DELIVERY",len(files),"Python files",len(stage),"asset/evidence hashes","git diff --check",check.returncode)
raise SystemExit(check.returncode)

