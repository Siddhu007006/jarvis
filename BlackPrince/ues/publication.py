"""Publish a pinned review recipe and launch Blender on disposable copies only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory, NamedTemporaryFile

from .anatomy import ROOT, load_anatomy

STAGE = ROOT / "staging/UES-0"
PUBLISHED = STAGE / "publication.json"
LAB = "BlackPrince_MovementLab.blend"
MASTER = "BlackPrince_Master.blend"
SOURCES = {
    MASTER: ROOT / MASTER,
    LAB: ROOT / "backups/M1.1_before/BlackPrince_MovementLab.blend1",
}
BINDING = ROOT / "movement_lab/binding.json"
LAB_INPUTS = (
    "movement_lab/clips.json","movement_lab/regions.json","movement_lab/binding.json",
    "verification/owner/automated_qualification.json",
)
SUPPORT = (
    "capabilities/ues_body_v1.json","ues/__init__.py","ues/anatomy.py","ues/motor.py",
    "ues/publication.py","ues/preview.py","ues/schemas/command.v1.json",
    "ues/schemas/state.v1.json","ues/schemas/execution.v1.json",
    "movement_lab/black_prince_movement_lab/__init__.py",
    "movement_lab/black_prince_movement_lab/motion.py",
) + LAB_INPUTS


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,prefix=path.name+".",suffix=".tmp",delete=False,
                            encoding="utf-8",mode="w",newline="\n") as f:
        tmp = Path(f.name)
        try:
            json.dump(data,f,indent=2,ensure_ascii=False)
            f.write("\n")
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def pinned_sources():
    binding = read(BINDING)
    entries = {MASTER:binding["master"],LAB:binding["lab"]}
    if load_anatomy().source_sha256!=entries[MASTER]:
        raise ValueError("Canonical anatomy targets a different Master")
    for dest,path in SOURCES.items():
        if sha(path)!=entries[dest]:
            raise ValueError(f"Pinned source has changed: {path}")
    return entries


def recipe():
    entries = pinned_sources()
    support = {name:sha(ROOT/name) for name in sorted(SUPPORT)}
    return {"schema":"mk37.ues.publication/1","assets":entries,"files":support,
            "poses":{"bind":"source rest matrices","retarget_calibration":None,"runtime_idle":None,
                     "legacy_playback":"original action slots"},
            "uses_disposable_preview":True}


def publish():
    report = read(STAGE/"verification/blender_verification.json")
    candidate = recipe()
    if (report["r6_frames_exact"]!=337 or report["bp8"]["frames"]!=11593 or
            report["assets"]!=candidate["assets"] or report.get("files")!=candidate["files"] or
            report["comparison_status"]!="PASS"):
        raise ValueError("Publish requires successful independent approved-motion regression")
    atomic_json(PUBLISHED,candidate)
    return candidate


def prepare(destination, expected=None):
    destination = Path(destination)
    if list(destination.iterdir()):
        raise ValueError("The preview directory must be empty")
    expected = read(PUBLISHED) if expected is None else expected
    if recipe()!=expected:
        raise ValueError("Publication hashes no longer match the verified inputs")
    for filename,source in SOURCES.items():
        path = destination/filename
        shutil.copyfile(source,path)
        if sha(path)!=expected["assets"][filename]:
            raise ValueError(f"Copy changed during publication: {filename}")
    for relative in LAB_INPUTS:
        path = destination/relative
        path.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/relative,path)
        if sha(path)!=expected["files"][relative]:
            raise ValueError(f"Copy changed during publication: {relative}")
    return destination/LAB


def launch(blender, smoke=None):
    if not blender.is_file():
        raise FileNotFoundError(f"Blender executable not found: {blender}")
    with TemporaryDirectory(prefix="blackprince-ues0-preview-") as scratch:
        lab = prepare(scratch)
        home = Path(scratch)/"settings"
        home.mkdir()
        owner = STAGE/"owner" if smoke is None else STAGE/"verification/native_owner"
        owner.mkdir(parents=True,exist_ok=True)
        env = dict(os.environ,BLENDER_USER_CONFIG=str(home),BLACKPRINCE_UES0_OWNER=str(owner),
                   TEMP=scratch,TMP=scratch,TMPDIR=scratch)
        args = [str(blender),"--factory-startup","--disable-autoexec",str(lab),"--python-exit-code","19",
                "--python",str(ROOT/"ues/preview.py")]
        if smoke is not None:
            args += ["--python",str(smoke)]
        subprocess.run(args,check=True,env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=("publish","open"))
    parser.add_argument("--blender",type=Path)
    parser.add_argument("--smoke",type=Path)
    args = parser.parse_args()
    if args.operation=="publish":
        print(json.dumps(publish()["assets"],indent=2))
    else:
        if args.blender is None:
            parser.error("open requires --blender")
        launch(args.blender,args.smoke)


if __name__=="__main__":
    main()

