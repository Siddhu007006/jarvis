"""Publish R2 after reconstruction and independent playback evidence."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.face26r1 import publication as prior
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE=base.ROOT/"staging/UES-2.6-R2"
EVIDENCE=STAGE/"verification"
PUBLISHED=STAGE/"publication.json"
FILES=("__init__.py","audit.py","surface.py","rim_probe.py","lid_trial.py","verify.py",
       "replay.py","review_plan.py","lab.py","publication.py","native_smoke.py","ocular_regression.py",
       "tests/test_review_plan.py")
PROOF=("audit.json","rim_probe.json","reconstruction.json","ocular_regression.json","blender_regression.json")


def recipe():
    if base.read(prior.PUBLISHED)!=prior.recipe():
        raise ValueError("The R1 baseline publication changed")
    reg=base.read(EVIDENCE/"blender_regression.json")
    f=base.read(EVIDENCE/"reconstruction.json")
    ocular=base.read(EVIDENCE/"ocular_regression.json")
    parent=inherited.recipe()
    assets=parent["foundation"]["assets"]
    if (reg["ues1_source"]!=parent or reg["comparison_status"]!="PASS" or reg["r6_frames_exact"]!=337
            or reg["bp8"]["clips"]!=294 or reg["bp8"]["frames"]!=11593
            or f["master_sha256"]!=assets[base.MASTER] or f["articulation"]!="PASS" or len(f["cases"])!=20
            or ocular["master_sha256"]!=assets[base.MASTER]
            or max(ocular["cases_max_coordinate_error_m"].values())>=2e-6):
        raise ValueError("Missing reconstruction, ocular or historical evidence")
    return {"schema":"mk37.ues2.facial_reconstruction_publication/1",
            "disposition":"STAGED_OWNER_REVIEW_LID_DEFECT_OPEN",
            "prior_sha256":base.sha(prior.PUBLISHED),"assets":assets,
            "source":{n:base.sha(base.ROOT/"face26r2"/n) for n in FILES},
            "evidence":{n:base.sha(EVIDENCE/n) for n in PROOF}}


def open_lab(blender,smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("The verified facial reconstruction inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues26r2-") as tmp:
        run=uuid4().hex
        lab=base.prepare(tmp,inherited.recipe()["foundation"])
        prefs=Path(tmp)/"prefs"
        prefs.mkdir()
        owner=EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env=dict(os.environ,BLENDER_USER_CONFIG=str(prefs),TEMP=tmp,TMP=tmp,TMPDIR=tmp,
                 OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        for section in ("UES0","UES24","UES25","UES26","UES26R1","UES26R2"):
            env["BLACKPRINCE_"+section+"_OWNER"]=str(owner)
        env["BLACKPRINCE_UES26R2_RUN"]=run
        args=[str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
              "--python-exit-code","19","--python",str(base.ROOT/"face26r2/lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(base.ROOT/"face26r2/native_smoke.py")))
        subprocess.run(args,env=env,check=True,timeout=180 if smoke else None)
        if smoke:
            got=base.read(EVIDENCE/"native.json")
            if (got["run_id"]!=run or not got["native"] or got["error"]
                    or got["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(got["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Facial reconstruction smoke failed: {got['error']}")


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
