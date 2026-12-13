"""Launch the staged shoulder experiment using the established disposable assets."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as one
from BlackPrince.ues2 import publication as two

STAGE=base.ROOT/"staging/UES-2.1"
EVIDENCE=STAGE/"verification"
PUBLISHED=STAGE/"publication.json"
SUPPORT=("__init__.py","profile.py","surface.py","lab.py","verify.py","replay.py",
         "publication.py","native_smoke.py","fold_trial.py","tests/test_shoulders.py")


def recipe():
    if base.read(two.PUBLISHED)!=two.recipe():
        raise ValueError("UES-2.0 publication changed")
    inherited=base.read(EVIDENCE/"blender_regression.json")
    current=one.recipe()
    if (inherited["ues1_source"]!=current or inherited["r6_frames_exact"]!=337 or
            inherited["bp8"]["clips"]!=294 or inherited["bp8"]["frames"]!=11593 or
            inherited["comparison_status"]!="PASS"):
        raise ValueError("Review requires the inherited native regression")
    shoulder=base.read(EVIDENCE/"shoulder.json")
    if shoulder["master_sha256"]!=current["foundation"]["assets"][base.MASTER]:
        raise ValueError("Shoulder evidence refers to a different Master")
    return {"schema":"mk37.ues2.shoulder_publication/1","stage":"owner_review",
            "ues20_sha256":base.sha(two.PUBLISHED),"assets":current["foundation"]["assets"],
            "sources":{name:base.sha(base.ROOT/"shoulder21"/name) for name in SUPPORT},
            "evidence":{name:base.sha(EVIDENCE/name) for name in ("shoulder.json","blender_regression.json")}}


def open_lab(blender,smoke):
    if base.read(PUBLISHED)!=recipe():
        raise ValueError("Shoulder review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues21-") as scratch:
        run_id=uuid4().hex
        lab=base.prepare(scratch,one.recipe()["foundation"])
        config=Path(scratch)/"preferences"
        config.mkdir()
        owner=EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env=dict(os.environ,BLENDER_USER_CONFIG=str(config),TEMP=scratch,TMP=scratch,TMPDIR=scratch,
                 BLACKPRINCE_UES0_OWNER=str(owner),BLACKPRINCE_UES21_SMOKE_ID=run_id,
                 OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        command=[str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
                 "--python-exit-code","19","--python",str(base.ROOT/"shoulder21/lab.py")]
        if smoke:
            command.insert(1,"--enable-event-simulate")
            command.extend(("--python",str(base.ROOT/"shoulder21/native_smoke.py")))
        subprocess.run(command,check=True,env=env,timeout=123 if smoke else None)
        if smoke:
            report=base.read(EVIDENCE/"native.json")
            if (report["error"] or not report["native"] or report["run_id"]!=run_id
                    or report["publication_sha256"]!=base.sha(PUBLISHED)
                    or not Path(report["scratch"]).samefile(lab.parent)):
                raise RuntimeError(f"Native shoulder Lab check failed: {report['error']}")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("operation",choices=("publish","open"))
    parser.add_argument("--smoke",action="store_true")
    parser.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    args=parser.parse_args()
    if args.operation=="publish":
        base.atomic_json(PUBLISHED,recipe())
    else:
        open_lab(args.blender,args.smoke)


if __name__=="__main__":
    main()
