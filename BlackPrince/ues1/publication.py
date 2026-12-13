"""Hash-pin the UES-1 review harness to the independently verified UES-0 assets."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from BlackPrince.ues import publication as foundation

STAGE = foundation.ROOT/"staging/UES-1"
EVIDENCE = STAGE/"verification/visual-review"
PUBLISHED = STAGE/"publication.json"
SUPPORT = ("ues1/__init__.py","ues1/kinematics.py","ues1/motion.py","ues1/lab.py","ues1/publication.py",
           "ues1/verify_blender.py","ues1/native_smoke.py","ues1/review.py","ues1/native_review_smoke.py")


def recipe():
    base = foundation.recipe()
    if base != foundation.read(foundation.PUBLISHED):
        raise ValueError("UES-0 approved publication does not match its inputs")
    return {"schema":"mk37.ues1.publication/1","foundation":base,
            "files":{name:foundation.sha(foundation.ROOT/name) for name in SUPPORT}}


def publish():
    report = foundation.read(EVIDENCE/"blender_regression.json")
    expected = recipe()
    if (report["comparison_status"]!="PASS" or report["r6_frames_exact"]!=337
            or report["bp8"]["clips"]!=294 or report["bp8"]["frames"]!=11593
            or report["ues1_source"]!=expected or report["continuous_native_pose"]["status"]!="PASS"):
        raise ValueError("Independent Blender replay and UES-1 parity are required")
    foundation.atomic_json(PUBLISHED,expected)
    return expected


def launch(blender, smoke=False):
    if not blender.is_file():
        raise FileNotFoundError(blender)
    expected = foundation.read(PUBLISHED)
    if expected != recipe():
        raise ValueError("UES-1 publication is stale")
    with TemporaryDirectory(prefix="blackprince-ues1-preview-") as scratch:
        lab = foundation.prepare(scratch,expected["foundation"])
        home = Path(scratch)/"settings"
        home.mkdir()
        owner = EVIDENCE/"native_owner" if smoke else STAGE/"owner"
        owner.mkdir(parents=True,exist_ok=True)
        options = dict(os.environ,BLENDER_USER_CONFIG=str(home),BLACKPRINCE_UES0_OWNER=str(owner),
                       TEMP=scratch,TMP=scratch,TMPDIR=scratch,OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",
                       MKL_NUM_THREADS="1")
        # Load only verified code from the worktree. Keep all Blender writes in scratch.
        args = [str(blender),"--factory-startup","--disable-autoexec",str(lab),
                "--python-exit-code","19","--python",str(foundation.ROOT/"ues1/lab.py")]
        if smoke:
            args.insert(1,"--enable-event-simulate")
            args.extend(("--python",str(foundation.ROOT/"ues1/native_review_smoke.py")))
        subprocess.run(args,env=options,check=True,timeout=75 if smoke else None)
        if smoke:
            report = foundation.read(EVIDENCE/"native_lab.json")
            if (not Path(report["scratch"]).samefile(lab.parent) or not report["native"]
                    or report["error"] or not report["checks"] or not all(report["checks"].values())):
                raise RuntimeError("Native smoke did not qualify this preview session")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=("publish","open"))
    parser.add_argument("--blender",type=Path)
    parser.add_argument("--smoke",action="store_true")
    args = parser.parse_args()
    if args.operation=="publish":
        print("Published UES-1",publish()["foundation"]["assets"])
    elif args.blender is not None:
        launch(args.blender,args.smoke)
    else:
        parser.error("open requires --blender")


if __name__=="__main__":
    main()
