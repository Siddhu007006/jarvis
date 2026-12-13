"""Independent Blender reopen, action integrity, and BP8 failure classification."""
import collections
import csv
import json
import sys
from pathlib import Path

import bpy

STAGE = Path(__file__).resolve().parents[1]
PROJECT = STAGE.parents[1]
BACKUP = PROJECT / "backups" / "M1.1_before"
sys.dont_write_bytecode = True
sys.path[:0] = [str(PROJECT/"verification"), str(STAGE/"movement_lab")]
import verify_foundation as base
from black_prince_movement_lab.motion import JOINT_LABELS, LIMITS
from black_prince_movement_lab.shoulder import NAME


def inspect_old_and_new(old, new):
    base.open_blend(old)
    predecessor = base.inspect()
    snapshot = base.evaluated_hashes()
    base.open_blend(new)
    current = base.inspect()
    assert current["actions"] == predecessor["actions"]
    prev_char, next_char = base.character(predecessor), base.character(current)
    keys = dict(next_char["meshes"]["body"]["morphs"])
    next_char["meshes"]["body"]["morphs"] = keys
    custom = keys.pop(NAME)
    assert custom["xyz"] == keys["Basis"]["xyz"]
    assert custom["relative"] == "Basis"
    assert prev_char == next_char, "M1.1 changed data outside the dormant additive shape"
    assert bpy.data.objects["body"].data.shape_keys.key_blocks[NAME].value == 0
    return snapshot, current


def historical_diagnosis():
    prior = base.load(base.HISTORY/"automated_qualification.json")
    failures = []
    for case in prior["cases"]:
        if case["verdict"] != "FAIL":
            continue
        text = case["reason"].lower()
        if "intrusion" in text:
            primary = "collision"
        elif "pad gap" in text:
            primary = "target/contact"
        elif "seam" in text or "stretch" in text or "compression" in text:
            primary = "deformation"
        elif "bone" in text or "orientation" in text:
            primary = "articulation"
        else:
            primary = "other or validation"
        witness = case.get("strain_witness") or {}
        category = case["id"].split(".")[0]
        supporting = primary=="deformation" and category in {"left_fingers","right_fingers","wrists","gestures"} and (
            "arm_Upper" in str(witness.get("worst_group","")))
        failures.append({"id":case["id"],"finding":primary,"reason":case["reason"],
                         "witness_frame":case["witness_frame"],"witness_joint":case["witness_joint"],
                         "supporting_arm_flag":supporting,
                         "interpretation":("Supporting-arm witness, investigate validation attribution" if supporting
                                           else "First observed failing gate; causal diagnosis may have other factors")})
    assert len(failures)==253
    report={"findings":dict(collections.Counter(f["finding"] for f in failures)),
            "supporting_arm_flags":sum(f["supporting_arm_flag"] for f in failures),"failures":failures}
    base.store(STAGE/"verification"/"historical_failure_inventory.json",report)
    return report["findings"]


def main():
    source=BACKUP/"BlackPrince_Master.blend"
    master=STAGE/"BlackPrince_Master.blend"
    lab=STAGE/"BlackPrince_MovementLab.blend"
    base.open_blend(source)
    raw=base.evaluated_hashes()
    _, character = inspect_old_and_new(source, master)
    assert base.evaluated_hashes()==raw
    _, diagnostic=inspect_old_and_new(BACKUP/"BlackPrince_MovementLab.blend1",lab)
    bp8 = base.verify_bp8()
    unresolved = base.approved_binding()
    assert base.evaluated_hashes()==raw
    assert not unresolved["rig"] and not unresolved["shape_keys"]
    bpy.context.scene.frame_set(1)
    report={"status":"PASS","blender":bpy.app.version_string,"approved_r6_exact_frames":len(raw),
            "original_bp8_replay":bp8,"unique_master_actions":sorted(character["actions"]),
            "preserved_lab_actions":sorted(diagnostic["actions"]),"existing_unbound_paths":unresolved,
            "preserved_artifacts":{},
            "historical_failure_classes":historical_diagnosis(),
            "candidate_master_sha256":base.sha(master),"candidate_lab_sha256":base.sha(lab)}
    for entry in base.load(BACKUP/"manifest.json"):
        name=entry["file"]
        digest=entry["sha256"]
        assert base.sha(PROJECT/name)==base.sha(BACKUP/name)==digest
        report["preserved_artifacts"][name]=digest
    base.store(STAGE/"verification"/"regression.json",report)
    base.store(STAGE/"movement_lab"/"binding.json",{
        "master":base.sha(master),"lab":base.sha(lab),"character":base.digest(base.character(character)),
    })
    controls={k:{"label":JOINT_LABELS[k],"bounds":list(bounds),"units":"fraction" if k in {"opp","curl"} else "degrees"}
              for k,bounds in LIMITS.items()}
    axes={"clavicle_protraction":"character vertical","clavicle_elevation":"character forward",
          "shoulder":"character forward, lateral, vertical and humerus long axis",
          "elbow":"bone-space hinge normal to bind forearm and character forward",
          "forearm":"forearm longitudinal axis","wrist":"separate flexion and deviation from bind palm plane",
          "digits":"MCP/CMC spread; MCP/PIP/DIP flexion in bind palm plane; thumb CMC adds longitudinal roll"}
    base.store(STAGE/"verification"/"control_manifest.json",{
        "version":"M1.1","side_ids":["L","R"],"handedness":"Blender right-handed, Z up, Y forward negative",
        "positions":"world-space metres","anatomical_axes":axes,"controls":controls,
        "target":"bounded wrist position (orientation is separately controlled by joint parameters)",
        "actuator":"portable motor_contract.Command; Blender generalized.Controller.execute",
        "feedback":["status","joint_values","wrist_m","target_errors_mm","collisions_mm","contacts","accepted_fraction","corrective_mm","notes"],
        "qualification":"Tested combinations are tracked separately from command limits.",
    })
    print("M1_1_REGRESSION",json.dumps(report),flush=True)


if __name__=="__main__":
    main()
