"""Publish and reopen the staged knees on the cumulative Movement Lab."""

import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from BlackPrince.core_body import publication as prior
from BlackPrince.lower_leg.profile import GUIDES
from BlackPrince.ues import publication as base
from BlackPrince.ues1 import publication as inherited


STAGE = base.ROOT / "staging/UES-2.12"
VERIFICATION = STAGE / "verification"
PUBLISHED = STAGE / "publication.json"
BLENDER = Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe")
SOURCES = ("profile.py", "lab.py", "verify.py", "publication.py", "smoke.py")


def recipe():
    prior_manifest = prior.STAGE / "publication.json"
    if base.read(prior_manifest) != prior.recipe():
        raise ValueError("The inherited core-body publication changed.")
    inventory = inherited.recipe()["foundation"]
    native = base.read(VERIFICATION / "native.json")
    if (native["status"] != "PASS" or not native["exact_reset"] or set(native["cases"]) != set(GUIDES)
            or native["source_sha256"] != inventory["assets"][base.MASTER]):
        raise ValueError("Knee verification does not match the protected Master.")
    return {"schema": "mk37.ues2.knee_publication/1", "assets": inventory["assets"],
            "core_body_sha256": base.sha(prior_manifest),
            "native_verification_sha256": base.sha(VERIFICATION / "native.json"),
            "source": {name: base.sha(base.ROOT / "lower_leg" / name) for name in SOURCES}}


def open_lab(blender, smoke):
    if recipe() != base.read(PUBLISHED):
        raise ValueError("The staged knee publication is stale.")
    with TemporaryDirectory(prefix="blackprince-knee-review-") as scratch:
        lab = base.prepare(scratch, inherited.recipe()["foundation"])
        prefs = Path(scratch) / "prefs"
        prefs.mkdir()
        owner = VERIFICATION / "native_owner" if smoke else STAGE / "owner"
        owner.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, BLENDER_USER_CONFIG=str(prefs), TEMP=scratch, TMP=scratch, TMPDIR=scratch,
                   OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                   BLACKPRINCE_CORE_PUBLICATION=base.sha(prior.STAGE / "publication.json"),
                   BLACKPRINCE_KNEE_PUBLICATION=base.sha(PUBLISHED))
        for phase in ("UES0", "UES24", "UES25", "UES26", "UES26R1", "UES26R2", "UES27", "UES28", "CORE", "KNEE"):
            env[f"BLACKPRINCE_{phase}_OWNER"] = str(owner)
        command = [str(blender), "--factory-startup", "--disable-autoexec", "--threads", "3", str(lab),
                   "--python-exit-code", "19", "--python", str(base.ROOT / "lower_leg/lab.py")]
        if smoke:
            command.extend(("--python", str(base.ROOT / "lower_leg/smoke.py")))
        subprocess.run(command, env=env, check=True, timeout=75 if smoke else None)
        if smoke:
            result = base.read(VERIFICATION / "movement_lab.json")
            if (result["status"] != "PASS" or result["publication"] != env["BLACKPRINCE_KNEE_PUBLICATION"]
                    or result["scratch"] != scratch):
                raise RuntimeError(f"Independent lower-leg Lab verification failed: {result}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("publish", "open"))
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--blender", type=Path, default=BLENDER)
    args = parser.parse_args()
    if args.operation == "publish":
        base.atomic_json(PUBLISHED, recipe())
    else:
        open_lab(args.blender, args.smoke)


if __name__ == "__main__":
    main()
