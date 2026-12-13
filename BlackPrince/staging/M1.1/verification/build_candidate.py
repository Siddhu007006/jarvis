"""Build an M1.1 review pair without altering the active character files."""
import hashlib
import json
from pathlib import Path

import bpy

STAGE = Path(__file__).resolve().parents[1]
PROJECT = STAGE.parents[1]
BACKUP = PROJECT / "backups" / "M1.1_before"
ADDED_KEY = "M1_1_Armhole_Residual"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def main():
    expected = json.loads((BACKUP/"manifest.json").read_text(encoding="utf-8"))
    for entry in expected:
        original = PROJECT/entry["file"]
        assert sha(original)==sha(BACKUP/entry["file"])==entry["sha256"], original
    use = (("BlackPrince_Master.blend","BlackPrince_Master.blend"),
           ("BlackPrince_MovementLab.blend1","BlackPrince_MovementLab.blend"))
    old_binding = json.loads((BACKUP/"movement_lab"/"binding.json").read_text(encoding="utf-8"))
    assert sha(BACKUP/use[0][0])==old_binding["master"]
    assert sha(BACKUP/use[1][0])==old_binding["lab"]
    for source,destination in use:
        target = STAGE/destination
        if target.exists():
            raise FileExistsError(target)
        bpy.ops.wm.open_mainfile(filepath=str(BACKUP/source),load_ui=True,use_scripts=False)
        body = bpy.data.objects["body"]
        key = body.shape_key_add(name=ADDED_KEY,from_mix=False)
        key.relative_key = body.data.shape_keys.reference_key
        key.value = 0.0
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(target),compress=True,relative_remap=False)
    print("M1_1_CANDIDATES_BUILT", flush=True)


if __name__ == "__main__":
    main()
