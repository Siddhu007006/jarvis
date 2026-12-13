"""Hash gate and disposable Blender launcher for the hand review."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.arm22 import publication as arm
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE=base.ROOT/"staging/UES-2.3"
EVIDENCE=STAGE/"verification"
PUBLISHED=STAGE/"publication.json"
SOURCES=("__init__.py","profile.py","contact.py","surface.py","audit.py","verify.py","replay.py",
         "lab.py","publication.py","native_smoke.py","clearance_study.py","tests/test_hand.py")


def recipe():
    if base.read(arm.PUBLISHED)!=arm.recipe():
        raise ValueError("Prior arm publication changed")
    prior=inherited.recipe()
    reg=base.read(EVIDENCE/"blender_regression.json")
    if (reg["ues1_source"]!=prior or reg["comparison_status"]!="PASS" or reg["r6_frames_exact"]!=337 or
            reg["bp8"]["clips"]!=294 or reg["bp8"]["frames"]!=11593):
        raise ValueError("Independent inherited replay is missing")
    parent=prior["foundation"]["assets"]
    for filename in ("hand.json","rig.json"):
        if base.read(EVIDENCE/filename)["master_sha256"]!=parent[base.MASTER]:
            raise ValueError("Hand evidence refers to a different Master")
    return {"schema":"mk37.ues2.hand_publication/1","disposition":"STAGED_OWNER_REVIEW",
            "prior_sha256":base.sha(arm.PUBLISHED),"assets":parent,
            "sources":{n:base.sha(base.ROOT/"hand23"/n) for n in SOURCES},
            "evidence":{n:base.sha(EVIDENCE/n) for n in ("blender_regression.json","rig.json","hand.json")}}


def open_lab(blender,smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("Hand review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues23-") as scratch:
        run_id=uuid4().hex
        lab=base.prepare(scratch,inherited.recipe()["foundation"])
        config=Path(scratch)/"prefs"
        config.mkdir()
        owner=EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env=dict(os.environ,TEMP=scratch,TMP=scratch,TMPDIR=scratch,BLENDER_USER_CONFIG=str(config),
                 BLACKPRINCE_UES0_OWNER=str(owner),BLACKPRINCE_UES23_RUN=run_id,
                 OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        args=[str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
              "--python-exit-code","19","--python",str(base.ROOT/"hand23"/"lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(base.ROOT/"hand23"/"native_smoke.py")))
        subprocess.run(args,env=env,check=True,timeout=166 if smoke else None)
        if smoke:
            answer=base.read(EVIDENCE/"native.json")
            if (answer["error"] or not answer["native"] or answer["run_id"]!=run_id or
                    answer["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(answer["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Hand Lab smoke failed: {answer['error']}")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("operation",choices=("open","publish"))
    p.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    p.add_argument("--smoke",action="store_true")
    a=p.parse_args()
    if a.operation=="publish":
        base.atomic_json(PUBLISHED,recipe())
    else:
        open_lab(a.blender,a.smoke)


if __name__=="__main__":
    main()
