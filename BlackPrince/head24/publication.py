"""Verify and reopen the staged cervical review on a disposable Movement Lab."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.hand23r1 import publication as prior
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE = base.ROOT/"staging/UES-2.4"
EVIDENCE = STAGE/"verification"
PUBLISHED = STAGE/"publication.json"
FILES = ("__init__.py","profile.py","surface.py","lab.py","audit.py","verify.py","replay.py",
         "publication.py","native_smoke.py","tests/test_cervical.py")


def recipe():
    if base.read(prior.PUBLISHED)!=prior.recipe():
        raise ValueError("The preceding hand review changed")
    parent = inherited.recipe()
    history = base.read(EVIDENCE/"blender_regression.json")
    proof = base.read(EVIDENCE/"cervical.json")
    assets = parent["foundation"]["assets"]
    if (history["ues1_source"]!=parent or history["comparison_status"]!="PASS" or
            history["r6_frames_exact"]!=337 or history["bp8"]["clips"]!=294 or
            history["bp8"]["frames"]!=11593 or proof["master_sha256"]!=assets[base.MASTER] or
            proof["articulation"]!="PASS"):
        raise ValueError("Cervical or independent regression evidence missing")
    return {"schema":"mk37.ues2.cervical_publication/1","disposition":"STAGED_OWNER_REVIEW",
            "prior_sha256":base.sha(prior.PUBLISHED),"assets":assets,
            "source":{name:base.sha(base.ROOT/"head24"/name) for name in FILES},
            "evidence":{name:base.sha(EVIDENCE/name) for name in
                        ("rig.json","cervical.json","blender_regression.json")}}


def open_lab(blender, smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("The verified cervical review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues24-") as scratch:
        run_id = uuid4().hex
        lab = base.prepare(scratch,inherited.recipe()["foundation"])
        config = Path(scratch)/"prefs"
        config.mkdir()
        owner = EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(exist_ok=True,parents=True)
        env = dict(os.environ,BLENDER_USER_CONFIG=str(config),TEMP=scratch,TMP=scratch,TMPDIR=scratch,
                   BLACKPRINCE_UES24_OWNER=str(owner),BLACKPRINCE_UES24_RUN=run_id,
                   BLACKPRINCE_UES0_OWNER=str(owner),BLACKPRINCE_UES23R1_RUN=run_id,
                   OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        command = [str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
                   "--python-exit-code","19","--python",str(base.ROOT/"head24/lab.py")]
        if smoke:
            command.insert(1,"--enable-event-simulate")
            command.extend(("--python",str(base.ROOT/"head24/native_smoke.py")))
        subprocess.run(command,env=env,check=True,timeout=180 if smoke else None)
        if smoke:
            proof = base.read(EVIDENCE/"native.json")
            if (proof["error"] or not proof["native"] or proof["run_id"]!=run_id
                    or proof["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(proof["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Cervical Blender smoke failed: {proof['error']}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("operation",choices=("open","publish"))
    p.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    p.add_argument("--smoke",action="store_true")
    a = p.parse_args()
    if a.operation=="publish":
        base.atomic_json(PUBLISHED,recipe())
    else:
        open_lab(a.blender,a.smoke)


if __name__=="__main__":
    main()
