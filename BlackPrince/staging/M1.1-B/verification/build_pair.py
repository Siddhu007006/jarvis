"""Build two review assets from the preserved R6/BP8 pair."""
import hashlib
import json
import sys
from pathlib import Path

import bpy

s=Path(__file__).resolve().parents[1]
root=s.parents[1]
back=root/"backups"/"M1.1-B_before"
sys.dont_write_bytecode=True
sys.path.insert(0,str(s/"movement_lab"))
from black_prince_movement_lab.distal import DistalController,KEY
from black_prince_movement_lab.motion import get_motion


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


manifest=json.loads((back/"manifest.json").read_text(encoding="utf-8"))
for row in manifest:
    assert sha(root/row["file"])==sha(back/row["file"])==row["sha256"],row["file"]
binding=json.loads((back/"movement_lab"/"binding.json").read_text(encoding="utf-8"))
paths=(("BlackPrince_Master.blend","BlackPrince_Master.blend",binding["master"]),
       ("backups/M1.1_before/BlackPrince_MovementLab.blend1","BlackPrince_MovementLab.blend",binding["lab"]))
distal_report={}
for source,name,digest in paths:
    output=s/name
    assert not output.exists(),output
    assert sha(back/source)==digest,source
    bpy.ops.wm.open_mainfile(filepath=str(back/source),load_ui=True,use_scripts=False)
    m=get_motion()
    assert not any(k.name.startswith(("M1_1A_","M1_1_")) for k in m.block)
    ctrl=DistalController(m)
    for side,surface in ctrl.surfaces.items():
        distal_report[side]={"source_vertices":len(surface.ids),"bind_coincidence_seam_vertices":len(surface.seam_ids),
                            "neutral_roll_from_bind_degrees":ctrl.limbs[side].offset}
    shape=m.body.shape_key_add(name=KEY,from_mix=False)
    shape.relative_key=m.body.data.shape_keys.reference_key
    shape.value=0.
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(output),compress=True,relative_remap=False)
(s/"verification"/"support_manifest.json").write_text(json.dumps(distal_report,indent=2),encoding="utf-8")
print("M1B_STAGE_BUILT",json.dumps(distal_report),flush=True)
