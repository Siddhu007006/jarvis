"""Stage a new Lab against a candidate Master; keep the active pair untouched.

This adapter reuses the historical BP8 keys for the existing upper-limb
controller. Changes that alter its binding or R6 playback need an explicitly
reviewed migration and updated tests before a pair can be promoted.
"""
import json
import shutil
import sys
from pathlib import Path

import bpy

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "verification"))
import verify_foundation as verify

OUT = Path(sys.argv[sys.argv.index("--")+1]).resolve()
MASTER_NAME = "BlackPrince_Master.blend"
LAB_NAME = "BlackPrince_MovementLab.blend"
MOTION = "BP8 Master Upper-Limb Motion"
MORPHS = "BP8 Master Pose Correctives"


def copy_inputs():
    (OUT / "movement_lab").mkdir(parents=True, exist_ok=False)
    (OUT / "verification" / "owner").mkdir(parents=True)
    for name in ("clips.json", "regions.json", "open_lab.py"):
        shutil.copyfile(ROOT / "movement_lab" / name, OUT / "movement_lab" / name)
    shutil.copytree(ROOT / "movement_lab" / "black_prince_movement_lab",
                    OUT / "movement_lab" / "black_prince_movement_lab", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(ROOT / "Open-MovementLab.ps1", OUT / "Open-MovementLab.ps1")


def stage_scene(template, manifest):
    scene = bpy.context.scene
    if scene.get("bp8_diagnostic") or any(o.name.startswith("BP8 ") for o in scene.objects):
        raise RuntimeError("Use a clean cumulative Master as the candidate")
    for name in manifest["source_actions"]:
        bpy.data.actions[name].use_fake_user = True
    with bpy.data.libraries.load(str(template), link=False) as (src, dst):
        dst.actions = [MOTION, MORPHS]
        dst.collections = ["BP8 diagnostic geometry"]
        dst.objects = [n for n in src.objects if n in {
            "BP8 Front", "BP8 Side", "BP8 Rear", "BP8 Three-quarter", "BP8 Left hand", "BP8 Right hand"}]
    scene.collection.children.link(dst.collections[0])
    for camera in dst.objects:
        scene.collection.objects.link(camera)
        camera.hide_set(True)
    scene.camera = bpy.data.objects["BP8 Three-quarter"]
    if verify.on(bpy.data.objects["Armature"], MOTION) or verify.on(bpy.data.objects["body"].data.shape_keys, MORPHS):
        raise RuntimeError("Existing BP8 channels cannot bind to this candidate")
    scene["bp8_diagnostic"] = True
    scene["bp8_master_action"] = MOTION
    scene["bp8_shape_action"] = MORPHS
    scene["bp8_approval_actions"] = manifest["source_actions"]
    scene.timeline_markers.clear()
    for clip in manifest["catalog"]:
        scene.timeline_markers.new(f"{clip['side']} {clip['title']}", frame=clip["start"])
    scene.render.fps = manifest["fps"]
    scene.render.fps_base = 1
    scene.frame_start = 1
    scene.frame_end = manifest["frames"]
    scene.frame_set(1)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.show_region_ui = True
                space.overlay.show_overlays = False
                region = space.region_3d
                region.view_location = (0, 0, 1.26)
                region.view_distance = 1.92
                region.view_rotation = scene.camera.rotation_euler.to_quaternion()
                region.view_perspective = "ORTHO"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / LAB_NAME), compress=True, relative_remap=False)


def prepare_unreviewed_reports(manifest, master_sha, lab_sha):
    folder = OUT / "verification" / "owner"
    previous = verify.load(ROOT / "verification" / "historical" / "BP8" / "automated_qualification.json")
    cases = [{
        "id": c["id"], "title": c["title"], "side": c["side"], "verdict": "NOT TESTED",
        "witness_frame": None, "witness_joint": None, "reason": "Re-run qualification for the staged diagnostic asset.",
    } for c in previous["cases"]]
    verify.store(folder / "automated_qualification.json", {
        "asset_sha256": lab_sha, "counts": {"NOT TESTED": len(cases)}, "cases": cases,
    })
    verify.store(folder / "manual_verification.json", {
        "origin": "Unreviewed staged update", "master_sha256": master_sha, "lab_sha256": lab_sha,
        "source_sha256": manifest["source_sha256"], "results": {c["id"]: {"verdict": "NOT TESTED"} for c in cases},
    })
    verify.store(folder / "readiness_matrix.json", [{
        "id": c["id"], "movement": c["title"], "side": c["side"], "automated": "NOT TESTED",
        "owner": "NOT TESTED", "qualified": False,
    } for c in cases])


def main():
    source = Path(bpy.data.filepath).resolve()
    if OUT.exists():
        raise FileExistsError(OUT)
    manifest = verify.load(ROOT / "movement_lab" / "clips.json")
    binding = verify.load(ROOT / "movement_lab" / "binding.json")
    template = ROOT / LAB_NAME
    if verify.sha(template) != binding["lab"]:
        raise RuntimeError("The active Lab no longer matches its recorded verification")
    if set(bpy.data.actions.keys()).intersection({MOTION, MORPHS}):
        raise RuntimeError("Choose a clean candidate Master without the old BP8 channels")
    candidate = verify.inspect()
    unbound = verify.approved_binding()
    source_match = verify.load(ROOT / "verification" / "consolidation_regression.json")
    if unbound != source_match["inherited_unresolved_action_paths"]:
        raise RuntimeError("R6 playback channels changed or no longer bind")
    snapshot = verify.evaluated_hashes()
    copy_inputs()
    shutil.copyfile(source, OUT / MASTER_NAME)
    stage_scene(template, manifest)
    verify.open_blend(OUT / LAB_NAME)
    staged = verify.inspect()
    if verify.character(candidate) != verify.character(staged):
        raise RuntimeError("Character data changed during staging")
    report = verify.verify_bp8()
    if verify.approved_binding() != unbound or verify.evaluated_hashes() != snapshot:
        raise RuntimeError("Staged Lab differs from its Master on R6 playback")

    master_sha = verify.sha(OUT / MASTER_NAME)
    lab_sha = verify.sha(OUT / LAB_NAME)
    prepare_unreviewed_reports(manifest, master_sha, lab_sha)
    fingerprint = verify.digest(verify.character(staged))
    verify.store(OUT / "verification" / "stage_regression.json", {
        "status": "STAGED_FOR_REVIEW", "master_sha256": master_sha, "lab_sha256": lab_sha,
        "pose_and_mesh_frames_matched_to_candidate": len(snapshot), "bp8_channel_replay": report,
        "matches_previous_character": fingerprint == binding["character"],
        "automated_anatomical_and_owner_qualification": "NOT TESTED",
    })
    verify.store(OUT / "movement_lab" / "binding.json", {"master": master_sha, "lab": lab_sha, "character": fingerprint})
    print("BP_STAGED", OUT, report, flush=True)


if __name__ == "__main__":
    main()
