"""Build the authoritative character and action libraries from the pinned backups."""
import json
import shutil
import sys
from pathlib import Path

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_sources import sha

ROOT = Path(__file__).resolve().parents[1]
BACKUPS = ROOT / "backups" / "sources"
VERIFY = ROOT / "verification"
ANIM = ROOT / "animations"
MASTER = ROOT / "BlackPrince_Master.blend"
LAB = ROOT / "BlackPrince_MovementLab.blend"
PRODUCTION = {"BP7 Upper Limb Motion", "bodyAction", "T-Pose"}
LEGACY_TESTS = {"ArmatureAction", "BlackPrince_UL234_V2_DeformationAwareMotion"}


def open_source(path):
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=True, use_scripts=False)


def write_library(path, names):
    bpy.data.libraries.write(str(path), {bpy.data.actions[name] for name in names}, fake_user=True, compress=True)


def main():
    source_manifest = json.loads((ROOT / "backups" / "source_manifest.json").read_text(encoding="utf-8"))
    for entry in source_manifest["sources"]:
        assert sha(BACKUPS / entry["name"]) == entry["sha256"], entry["name"]
    for path in (MASTER, LAB, ANIM / "authored_actions.blend", ANIM / "diagnostics" / "historical_actions.blend"):
        if path.exists():
            raise FileExistsError(path)
    legacy = BACKUPS / "BlackPrince_hands_test_2.blend"
    diagnostic = BACKUPS / "BlackPrince_hands_test_1.blend"
    current = json.loads((VERIFY / "BlackPrince_hands_test_2.inventory.json").read_text(encoding="utf-8"))
    tests = json.loads((VERIFY / "BlackPrince_hands_test_1.inventory.json").read_text(encoding="utf-8"))
    for prop in ("bones", "vrm", "character_transforms", "materials", "rig_constraints"):
        assert current[prop] == tests[prop], prop
    for ob, info in current["meshes"].items():
        assert all(value == tests["meshes"][ob][key] for key, value in info.items() if key != "morph_animation"), ob
    assert set(current["actions"]) == PRODUCTION | LEGACY_TESTS
    assert all(current["actions"][name] == tests["actions"][name] for name in current["actions"])
    (ANIM / "diagnostics").mkdir(parents=True, exist_ok=True)
    open_source(diagnostic)
    write_library(ANIM / "diagnostics" / "historical_actions.blend", set(tests["actions"]) - PRODUCTION)
    shutil.copyfile(diagnostic, LAB)
    assert sha(diagnostic) == sha(LAB)
    open_source(legacy)
    write_library(ANIM / "authored_actions.blend", PRODUCTION)
    for name in LEGACY_TESTS:
        action = bpy.data.actions[name]
        assert action.users == int(action.use_fake_user), f"{name} is in use"
        bpy.data.actions.remove(action)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(MASTER), compress=True, relative_remap=False)
    print("FOUNDATION_BUILT", MASTER.name, LAB.name, flush=True)


if __name__ == "__main__":
    main()
