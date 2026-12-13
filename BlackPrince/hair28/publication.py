"""Publish a disposable native Lab with pinned reviewed source and checks."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.oral27 import publication as prior
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE=base.ROOT/"staging/UES-2.8"
EVIDENCE=STAGE/"verification"
PUBLISHED=STAGE/"publication.json"
FILES=("__init__.py","audit.py","dynamics.py","review_plan.py","verify.py","replay.py","lab.py",
       "publication.py","native_smoke.py","tests/test_hair.py")


def recipe():
    if base.read(prior.PUBLISHED)!=prior.recipe():
        raise ValueError("The pinned oral baseline changed")
    review=base.read(EVIDENCE/"dynamics.json")
    reg=base.read(EVIDENCE/"blender_regression.json")
    foundation=inherited.recipe()
    assets=foundation["foundation"]["assets"]
    if (review["status"]!="PASS" or not review["exact_neutral"] or review["source_sha256"]!=assets[base.MASTER]
            or reg["ues1_source"]!=foundation or reg["comparison_status"]!="PASS"
            or reg["r6_frames_exact"]!=337 or reg["bp8"]["clips"]!=294 or reg["bp8"]["frames"]!=11593):
        raise ValueError("Missing independent hair or historical playback evidence")
    proofs=("source.json","dynamics.json","blender_regression.json")
    return {"schema":"mk37.ues2.hair_publication/1","disposition":"STAGED_OWNER_REVIEW",
            "prior_sha256":base.sha(prior.PUBLISHED),"assets":assets,
            "source":{n:base.sha(base.ROOT/"hair28"/n) for n in FILES},
            "evidence":{n:base.sha(EVIDENCE/n) for n in proofs}}


def open_lab(blender,smoke=False):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("Hair review inputs differ from the verified publication")
    with TemporaryDirectory(prefix="blackprince-ues28-") as tmp:
        run=uuid4().hex
        lab=base.prepare(tmp,inherited.recipe()["foundation"])
        prefs=Path(tmp)/"prefs"
        prefs.mkdir()
        owner=EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env=dict(os.environ,BLENDER_USER_CONFIG=str(prefs),TEMP=tmp,TMP=tmp,TMPDIR=tmp,
                 OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        for section in ("UES0","UES24","UES25","UES26","UES26R1","UES26R2","UES27","UES28"):
            env["BLACKPRINCE_"+section+"_OWNER"]=str(owner)
        env["BLACKPRINCE_UES28_RUN"]=run
        args=[str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
              "--python-exit-code","19","--python",str(base.ROOT/"hair28/lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(base.ROOT/"hair28/native_smoke.py")))
        subprocess.run(args,env=env,check=True,timeout=150 if smoke else None)
        if smoke:
            got=base.read(EVIDENCE/"native.json")
            if (got["run_id"]!=run or not got["native"] or got["error"]
                    or got["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(got["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Hair review smoke failed: {got['error']}")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("operation",choices=("open","publish"))
    p.add_argument("--smoke",action="store_true")
    p.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    a=p.parse_args()
    if a.operation=="publish":
        base.atomic_json(PUBLISHED,recipe())
    else:
        open_lab(a.blender,a.smoke)


if __name__=="__main__":
    main()
