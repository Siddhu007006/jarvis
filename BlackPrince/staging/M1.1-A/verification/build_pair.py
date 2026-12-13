"""Stage independent models with dormant structural shoulders and local seam normals."""
import hashlib
import json
from pathlib import Path

import bpy

STAGE=Path(__file__).resolve().parents[1]
PROJECT=STAGE.parents[1]
BACKUP=PROJECT/"backups"/"M1.1-A_before"
ROOT=STAGE/"verification"
KEY="M1_1A_StructuralShoulders"
GROUP="M1_1A_ShoulderSurfaceNormals"


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def main():
    expected=json.loads((BACKUP/"manifest.json").read_text(encoding="utf-8"))
    for entry in expected:
        name=entry["file"]
        assert sha(PROJECT/name)==sha(BACKUP/name)==entry["sha256"],name
    before=PROJECT/"staging"/"M1.1"
    verified=before/"BlackPrince_MovementLab.blend1"
    if sha(verified)!=json.loads((before/"movement_lab"/"binding.json").read_text(encoding="utf-8"))["lab"]:
        raise RuntimeError("Cannot identify verified pre-owner-save M1.1 Lab")
    retained=BACKUP/"staging/M1.1/BlackPrince_MovementLab.blend1"
    if not retained.exists():
        import shutil
        shutil.copyfile(verified,retained)
    assert sha(retained)==sha(verified)
    manifest=json.loads((ROOT/"bind_boundaries.json").read_text(encoding="utf-8"))
    seams=set()
    for side in manifest.values():
        for row in side["edges"]:
            if row["coplanar_seam_pair"]:
                seams.update(row["edge"])
                seams.update(v for pair in row["coplanar_seam_pair"] for v in pair)
    for name,source in (("BlackPrince_Master.blend",BACKUP/"staging/M1.1/BlackPrince_Master.blend"),
                        ("BlackPrince_MovementLab.blend",retained)):
        result=STAGE/name
        if result.exists():
            raise FileExistsError(result)
        bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=True,use_scripts=False)
        skin=bpy.data.objects["body"]
        key=skin.shape_key_add(name=KEY,from_mix=False)
        key.relative_key=skin.data.shape_keys.reference_key
        key.value=0.
        group=skin.vertex_groups.new(name=GROUP)
        group.add(sorted(seams),1.0,"REPLACE")
        weld=skin.modifiers.new(GROUP,"WELD")
        weld.mode="ALL"
        weld.merge_threshold=.000025
        weld.vertex_group=GROUP
        weld.show_viewport=False
        weld.show_render=False
        bpy.context.preferences.filepaths.save_version=0
        bpy.ops.wm.save_as_mainfile(filepath=str(result),compress=True,relative_remap=False)
    print("SHOULDER_PAIR_SAVED",len(seams),flush=True)


if __name__=="__main__":
    main()
