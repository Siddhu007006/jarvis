"""Record staged-file integrity and verification artifacts without modifying a source asset."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
STAGE = HERE.parent
ROOT = HERE.parents[3]


def sha(path):
    with open(path,"rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()


before = json.loads((HERE/"before.json").read_text(encoding="utf-8-sig"))
governance = {"AGENTS.md","BlackPrince/DEVELOPMENT.md","BlackPrince/capabilities/phases.json"}
sources = {}
for row in before:
    p = ROOT/row["file"]
    record = HERE/(p.name+".before") if row["file"] in governance else p
    sources[row["file"]] = sha(record)==row["sha256"]
    assert sources[row["file"]], row["file"]
sources.update({p:sha(ROOT/p) for p in sorted(governance)})

checked = list(STAGE.rglob("*.py"))
for path in checked:
    ast.parse(path.read_text(encoding="utf-8-sig"),str(path))
binding = json.loads((STAGE/"movement_lab/binding.json").read_text(encoding="utf-8"))
for label,name in (("master","BlackPrince_Master.blend"),("lab","BlackPrince_MovementLab.blend")):
    assert binding[label]==sha(STAGE/name)

git = ["git","--no-optional-locks","-c","core.safecrlf=false"]
checks = subprocess.run(git+["diff","--check"],cwd=ROOT,text=True,capture_output=True)
status = subprocess.run(git+["status","--porcelain=v1"],cwd=ROOT,check=True,text=True,capture_output=True)
(HERE/"git-after.txt").write_text(status.stdout,encoding="utf-8")
per_file = {p.relative_to(STAGE).as_posix():sha(p) for p in sorted(STAGE.rglob("*"))
            if p.is_file() and p.name!="integrity.json" and p.name!="contact_manual.json"}
result = {"verified_before_state":sources,"syntax_files":len(checked),"git_diff_check_exit":checks.returncode,
          "git_diff_check_output":checks.stdout+checks.stderr,"asset_binding":binding,"stage_sha256":per_file}
(HERE/"integrity.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
print(f"Parsed {len(checked)} Python files. git diff --check exit {checks.returncode}. Verified {len(sources)} protected paths.")
if checks.returncode:
    raise SystemExit(checks.returncode)

