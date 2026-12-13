"""Verify the staged R1 recipe and open it on disposable Blender assets."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.hand23 import publication as prior
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE=base.ROOT/"staging/UES-2.3-R1"
EVIDENCE=STAGE/"verification"
PUBLISHED=STAGE/"publication.json"
FILES=("__init__.py","arch.py","surface.py","grasp.py","mesh.py","lab.py","verify.py",
       "replay.py","publication.py","native_smoke.py","tests/test_r1.py")


def recipe():
    if base.read(prior.PUBLISHED)!=prior.recipe():
        raise ValueError("UES-2.3 inputs have changed")
    parent=inherited.recipe()
    accepted=base.read(EVIDENCE/"blender_regression.json")
    if (accepted["ues1_source"]!=parent or accepted["comparison_status"]!="PASS" or
            accepted["r6_frames_exact"]!=337 or accepted["bp8"]["clips"]!=294 or
            accepted["bp8"]["frames"]!=11593):
        raise ValueError("R6/BP8 independent replay evidence is missing")
    assets=parent["foundation"]["assets"]
    if base.read(EVIDENCE/"r1.json")["master_sha256"]!=assets[base.MASTER]:
        raise ValueError("R1 evidence came from a different Master")
    return {"schema":"mk37.ues2.hand_r1_publication/1","disposition":"STAGED_OWNER_REVIEW",
            "prior_sha256":base.sha(prior.PUBLISHED),"assets":assets,
            "source":{n:base.sha(base.ROOT/"hand23r1"/n) for n in FILES},
            "evidence":{n:base.sha(EVIDENCE/n) for n in ("r1.json","blender_regression.json")},
            "owner_audit_sha256":base.sha(STAGE/"owner_audit.json")}


def open_lab(blender,smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("R1 review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues23r1-") as scratch:
        run_id=uuid4().hex
        lab=base.prepare(scratch,inherited.recipe()["foundation"])
        config=Path(scratch)/"prefs"
        config.mkdir()
        owner=EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(exist_ok=True,parents=True)
        env=dict(os.environ,BLENDER_USER_CONFIG=str(config),TEMP=scratch,TMP=scratch,TMPDIR=scratch,
                 BLACKPRINCE_UES0_OWNER=str(owner),BLACKPRINCE_UES23R1_RUN=run_id,
                 OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        args=[str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
              "--python-exit-code","19","--python",str(base.ROOT/"hand23r1/lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(base.ROOT/"hand23r1/native_smoke.py")))
        subprocess.run(args,env=env,check=True,timeout=195 if smoke else None)
        if smoke:
            result=base.read(EVIDENCE/"native.json")
            if (result["error"] or not result["native"] or result["run_id"]!=run_id or
                    result["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(result["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"R1 Blender smoke failed: {result['error']}")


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
