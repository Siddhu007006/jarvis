"""Publish a verified arm review and launch the same disposable Movement Lab."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as foundation
from BlackPrince.shoulder21 import publication as shoulder

STAGE = base.ROOT/"staging/UES-2.2"
EVIDENCE = STAGE/"verification"
PUBLISHED = STAGE/"publication.json"
SUPPORT = ("__init__.py","profile.py","surface.py","lab.py","verify.py","rig_audit.py",
           "replay.py","publication.py","native_smoke.py","tests/test_arm.py")


def recipe():
    if shoulder.recipe()!=base.read(shoulder.PUBLISHED):
        raise ValueError("The UES-2.1 publication has changed")
    parent = foundation.recipe()
    reg = base.read(EVIDENCE/"blender_regression.json")
    arm = base.read(EVIDENCE/"arm.json")
    bind = base.read(EVIDENCE/"rig.json")
    if (reg["ues1_source"]!=parent or reg["comparison_status"]!="PASS" or
            reg["r6_frames_exact"]!=337 or reg["bp8"]["frames"]!=11593 or reg["bp8"]["clips"]!=294):
        raise ValueError("Pinned R6 and BP8 replay is missing")
    verified = parent["foundation"]["assets"]
    if arm["master_sha256"]!=verified[base.MASTER] or bind["master_sha256"]!=verified[base.MASTER]:
        raise ValueError("Arm measurements refer to a different master")
    return {"schema":"mk37.ues2.arm_publication/1","disposition":"STAGED_OWNER_REVIEW",
            "prior_sha256":base.sha(shoulder.PUBLISHED),"assets":verified,
            "sources":{name:base.sha(base.ROOT/"arm22"/name) for name in SUPPORT},
            "evidence":{name:base.sha(EVIDENCE/name) for name in ("blender_regression.json","arm.json","rig.json")}}


def open_lab(blender, smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("Arm review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues22-") as scratch:
        run_id = uuid4().hex
        lab = base.prepare(scratch,foundation.recipe()["foundation"])
        config = Path(scratch)/"preferences"
        config.mkdir()
        owner = EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env = dict(os.environ,BLENDER_USER_CONFIG=str(config),TEMP=scratch,TMP=scratch,TMPDIR=scratch,
                   BLACKPRINCE_UES0_OWNER=str(owner),BLACKPRINCE_UES22_RUN=run_id,
                   OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        cmd = [str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
               "--python-exit-code","19","--python",str(base.ROOT/"arm22/lab.py")]
        if smoke:
            cmd.insert(1,"--enable-event-simulate")
            cmd.extend(("--python",str(base.ROOT/"arm22/native_smoke.py")))
        subprocess.run(cmd,check=True,env=env,timeout=145 if smoke else None)
        if smoke:
            result = base.read(EVIDENCE/"native.json")
            if (result["error"] or not result["native"] or result["run_id"]!=run_id or
                    result["publication_sha256"]!=base.sha(PUBLISHED) or
                    not Path(result["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Native arm Lab checks failed: {result['error']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation",choices=("open","publish"))
    parser.add_argument("--smoke",action="store_true")
    parser.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    args = parser.parse_args()
    if args.operation=="publish":
        base.atomic_json(PUBLISHED,recipe())
    else:
        open_lab(args.blender,args.smoke)


if __name__ == "__main__":
    main()
