"""Launch the existing Movement Lab with the staged core-body controls."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from BlackPrince.hair28 import publication as hair
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited

STAGE = base.ROOT / "staging/UES-Core"
FILES = ("__init__.py", "profile.py", "surface.py", "lab.py", "verify.py", "publication.py", "smoke.py")
VERIFICATION = STAGE / "verification"


def recipe():
    if base.read(hair.PUBLISHED) != hair.recipe():
        raise ValueError("The inherited staged hair inputs changed.")
    assets = inherited.recipe()["foundation"]["assets"]
    check = base.read(VERIFICATION / "native_core.json")
    regression = base.read(VERIFICATION / "blender_regression.json")
    if (check["source_sha256"] != assets[base.MASTER] or not check["exact_neutral"]
            or len(check["cases"]) != 5 or regression["comparison_status"] != "PASS"
            or regression["r6_frames_exact"] != 337 or regression["bp8"]["frames"] != 11593):
        raise ValueError("Staged core-body verification does not match the protected asset.")
    return {"schema": "mk37.ues.core_body_publication/1", "assets": assets,
            "hair_stage_sha256": base.sha(hair.PUBLISHED),
            "source": {n: base.sha(base.ROOT / "core_body" / n) for n in FILES},
            "evidence": {n: base.sha(VERIFICATION / n) for n in ("native_core.json", "blender_regression.json")}}


def open_lab(blender, smoke):
    publication = STAGE / "publication.json"
    expected = base.read(publication)
    if expected != recipe():
        raise ValueError("Core-body review inputs differ from their publication.")
    with TemporaryDirectory(prefix="blackprince-core-review-") as scratch:
        lab = base.prepare(scratch, inherited.recipe()["foundation"])
        prefs = Path(scratch) / "prefs"
        prefs.mkdir()
        owner = VERIFICATION / "native_owner" if smoke else STAGE / "owner"
        owner.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, BLENDER_USER_CONFIG=str(prefs), TEMP=scratch, TMP=scratch, TMPDIR=scratch,
                   OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        for phase in ("UES0", "UES24", "UES25", "UES26", "UES26R1", "UES26R2", "UES27", "UES28", "CORE"):
            env[f"BLACKPRINCE_{phase}_OWNER"] = str(owner)
        env["BLACKPRINCE_CORE_PUBLICATION"] = base.sha(publication)
        command = [str(blender), "--factory-startup", "--disable-autoexec", "--threads", "3", str(lab),
                   "--python-exit-code", "19", "--python", str(base.ROOT / "core_body/lab.py")]
        if smoke:
            command.extend(("--python", str(base.ROOT / "core_body/smoke.py")))
        subprocess.run(command, env=env, check=True, timeout=70 if smoke else None)
        if smoke:
            result = base.read(VERIFICATION / "movement_lab.json")
            if (result["status"] != "PASS" or result["publication"] != env["BLACKPRINCE_CORE_PUBLICATION"]
                    or result["scratch"] != scratch):
                raise RuntimeError(f"Independent Movement Lab smoke did not pass: {result['status']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("publish", "open"))
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--blender", type=Path, default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    args = parser.parse_args()
    if args.operation == "publish":
        base.atomic_json(STAGE / "publication.json", recipe())
    else:
        open_lab(args.blender, args.smoke)


if __name__ == "__main__":
    main()
