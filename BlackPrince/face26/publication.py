"""Hash-pin the staged facial review and reopen it on disposable assets."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.eye25 import publication as prior
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE=base.ROOT/"staging/UES-2.6"
EVIDENCE=STAGE/"verification"
PUBLISHED=STAGE/"publication.json"
FILES=("__init__.py","profile.py","surface.py","lab.py","audit.py","verify.py","replay.py",
       "publication.py","native_smoke.py","tests/test_face.py")


def recipe():
    if base.read(prior.PUBLISHED)!=prior.recipe():
        raise ValueError("The UES-2.5 review inputs changed")
    reg=base.read(EVIDENCE/"blender_regression.json")
    proof=base.read(EVIDENCE/"facial.json")
    parent=inherited.recipe()
    assets=parent["foundation"]["assets"]
    if (reg["ues1_source"]!=parent or reg["comparison_status"]!="PASS" or reg["r6_frames_exact"]!=337
            or reg["bp8"]["clips"]!=294 or reg["bp8"]["frames"]!=11593
            or proof["master_sha256"]!=assets[base.MASTER] or proof["articulation"]!="PASS"):
        raise ValueError("Missing facial or independent playback evidence")
    return {"schema":"mk37.ues2.facial_publication/1","disposition":"STAGED_OWNER_REVIEW",
            "prior_sha256":base.sha(prior.PUBLISHED),"assets":assets,
            "source":{n:base.sha(base.ROOT/"face26"/n) for n in FILES},
            "evidence":{n:base.sha(EVIDENCE/n) for n in ("rig.json","facial.json","blender_regression.json")}}


def open_lab(blender,smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("The verified facial review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues26-") as tmp:
        run=uuid4().hex
        lab=base.prepare(tmp,inherited.recipe()["foundation"])
        prefs=Path(tmp)/"prefs"
        prefs.mkdir()
        owner=EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env=dict(os.environ,BLENDER_USER_CONFIG=str(prefs),TEMP=tmp,TMP=tmp,TMPDIR=tmp,
                 BLACKPRINCE_UES0_OWNER=str(owner),BLACKPRINCE_UES24_OWNER=str(owner),
                 BLACKPRINCE_UES25_OWNER=str(owner),BLACKPRINCE_UES26_OWNER=str(owner),
                 BLACKPRINCE_UES26_RUN=run,OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        args=[str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
              "--python-exit-code","19","--python",str(base.ROOT/"face26/lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(base.ROOT/"face26/native_smoke.py")))
        subprocess.run(args,env=env,check=True,timeout=180 if smoke else None)
        if smoke:
            proof=base.read(EVIDENCE/"native.json")
            if (proof["run_id"]!=run or not proof["native"] or proof["error"]
                    or proof["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(proof["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Facial native smoke failed: {proof['error']}")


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
