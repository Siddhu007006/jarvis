"""Record the owner disposition and the staged collision handoff."""
from pathlib import Path
import hashlib
import json

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
registry = ROOT/"BlackPrince/capabilities/phases.json"
data = json.loads(registry.read_text(encoding="utf-8"))
b = next(p for p in data["phases"] if p["id"]=="m1.1-b-distal")
b["implementation_status"] = "STAGED; REGRESSION-SAFE CONTROLLER RETAINED IN M1.1-C"
b["owner_verification_status"] = "REVIEWED; OWNER REPORTS SIMILAR MOVEMENT AND AUTHORIZES PROCEEDING"
b["approval_status"] = "PROCEED AUTHORIZED; NO INDEPENDENT DISTAL QUALIFICATION OR PROMOTION"
b["accepted_limitations"].append("Six deep-elbow compression cases deferred: elbow:L, elbow:R, elbow:B, repeat:L, repeat:R, repeat:B.")
c = next(p for p in data["phases"] if p["id"]=="m1.1-c")
fresh = json.loads((HERE/"contact_verification.json").read_text(encoding="utf-8"))
native = json.loads((HERE/"native_contact.json").read_text(encoding="utf-8"))
reopen = json.loads((HERE/"reopen.json").read_text(encoding="utf-8"))
assert fresh["counts"].get("FAIL",0)==0 and native["pass"] and reopen["status"]=="PASS"
c.update({
    "body_region_scope":["upper limbs","body contact","skirt and bodice contact"],
    "implementation_status":"STAGED FOR OWNER MANUAL REVIEW",
    "automated_verification_status":{"collision":fresh["counts"],"native_sidebar_checks":len(native["checks"])},
    "owner_verification_status":"NOT TESTED",
    "approval_status":"PENDING OWNER REVIEW; NO PROMOTION",
    "baseline_version":"BP7 R6 character with the regression-verified M1.1-B distal candidate",
    "baseline_sha256":reopen["binding"]["master"],
    "candidate_master_sha256":reopen["binding"]["master"],
    "candidate_lab_sha256":reopen["binding"]["lab"],
    "known_defects":["Deferred M1.1-A shoulder twisting, high-elevation volume loss and garment gaps",
                     "Deferred M1.1-B deep-elbow compression in six checks",
                     "Mirrored simultaneous across-torso preset remains limited to a safe partial route"],
    "accepted_limitations":[],
    "regression_verification_status":"PASS - 337 exact R6 frames on both assets, 11,593 BP8 frames across 294 clips",
    "evidence":["staging/M1.1-C/verification/reopen.json","staging/M1.1-C/verification/contact_verification.json",
                "staging/M1.1-C/verification/native_contact.json","staging/M1.1-C/verification/owner_checklist.md"],
})
for path in (registry,ROOT/"AGENTS.md",ROOT/"BlackPrince/DEVELOPMENT.md"):
    recorded = HERE/(path.name+".before")
    assert path.read_bytes()==recorded.read_bytes(), f"Concurrent modification of {path}"
registry.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
agents = ROOT/"AGENTS.md"
with agents.open(newline="",encoding="utf-8") as stream:
    content = stream.read()
old = "Use `BlackPrince/staging/M1.1-B` for the elbow, forearm and wrist owner review. Keep active assets and prior evidence intact. Do not begin M1.1-C or another body region without explicit owner approval."
new = "The owner reviewed M1.1-B and authorized proceeding, with six deep-elbow cases deferred. Use `BlackPrince/staging/M1.1-C` for collision and contact owner review. Preserve active assets and prior evidence. Do not promote M1.1-C or start M1.1-D without explicit owner approval."
assert old in content
with agents.open("w",newline="",encoding="utf-8") as stream:
    stream.write(content.replace(old,new))
doc = ROOT/"BlackPrince/DEVELOPMENT.md"
with doc.open(newline="",encoding="utf-8") as stream:
    content = stream.read()
old = "Current gate: M1.1-B distal owner visual review. The owner rejected M1.1 and M1.1-A and deferred shoulder work. The prior consolidation remains active. Read `staging/M1.1-B/README.md`. Do not promote the candidate or begin M1.1-C before explicit owner approval."
new = "The current owner gate is M1.1-C collision and contact. The owner rejected M1.1 and M1.1-A, deferred shoulder work, and authorized proceeding after the M1.1-B review with six deep-elbow compression cases deferred. The prior consolidation remains active. Review `staging/M1.1-C/README.md` before promotion or any M1.1-D work, both of which require explicit owner approval."
assert old in content
with doc.open("w",newline="",encoding="utf-8") as stream:
    stream.write(content.replace(old,new))

