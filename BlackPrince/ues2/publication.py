"""Independent UES-2.0 package built on the unchanged published UES-1 assets."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as ues1

STAGE = base.ROOT/"staging/UES-2.0"
EVIDENCE = STAGE/"verification"
PUBLISHED = STAGE/"publication.json"
SUPPORT = ("__init__.py","anatomical.py","deformation.py","inventory.py","blender_surface.py",
           "lab.py","publication.py","native_smoke.py")


def recipe():
    prior = base.read(ues1.PUBLISHED)
    if prior!=ues1.recipe():
        raise ValueError("UES-1 publication changed")
    inventory = base.read(EVIDENCE/"inventory.json")
    if inventory["master_sha256"]!=prior["foundation"]["assets"][base.MASTER]:
        raise ValueError("Inventory refers to a different asset")
    return {"schema":"mk37.ues2.publication/1","ues1_sha256":base.sha(ues1.PUBLISHED),
            "assets":prior["foundation"]["assets"],"inventory_sha256":base.sha(EVIDENCE/"inventory.json"),
            "sources":{name:base.sha(base.ROOT/"ues2"/name) for name in SUPPORT}}


def publish():
    current = recipe()
    replay = base.read(EVIDENCE/"blender_regression.json")
    if (replay["comparison_status"]!="PASS" or replay["r6_frames_exact"]!=337
            or replay["bp8"]["clips"]!=294 or replay["bp8"]["frames"]!=11593
            or replay["ues1_source"]!=ues1.recipe()):
        raise ValueError("UES-2.0 requires independent inherited replay")
    base.atomic_json(PUBLISHED,current)


def open_lab(blender, smoke):
    if recipe()!=base.read(PUBLISHED):
        raise ValueError("UES-2.0 review inputs changed")
    with TemporaryDirectory(prefix="blackprince-ues20-") as scratch:
        lab = base.prepare(scratch,ues1.recipe()["foundation"])
        config = Path(scratch)/"preferences"
        config.mkdir()
        owner = EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        env = dict(os.environ,BLENDER_USER_CONFIG=str(config),TEMP=scratch,TMP=scratch,TMPDIR=scratch,
                   BLACKPRINCE_UES0_OWNER=str(owner),OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
        args = [str(blender),"--factory-startup","--disable-autoexec","--threads","4",str(lab),
                "--python-exit-code","19","--python",str(base.ROOT/"ues2/lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(base.ROOT/"ues2/native_smoke.py")))
        subprocess.run(args,check=True,env=env,timeout=95 if smoke else None)
        if smoke:
            report = base.read(EVIDENCE/"native.json")
            if report["error"] or not report["native"] or not Path(report["scratch"]).samefile(lab.parent):
                raise RuntimeError("Native anatomical Lab checks failed")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("operation",choices=("publish","open"))
    p.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    p.add_argument("--smoke",action="store_true")
    args = p.parse_args()
    if args.operation=="publish":
        publish()
    else:
        open_lab(args.blender,args.smoke)


if __name__=="__main__":
    main()
