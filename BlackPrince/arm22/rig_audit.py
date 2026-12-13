"""Inspect rest topology, deformation weights and pre-existing arm correctives."""
from collections import Counter
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from BlackPrince.arm22.profile import ArmAnatomy
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha


def inventory():
    model = load_anatomy()
    arm = ArmAnatomy(model)
    rig = bpy.data.objects["Armature"]
    body = bpy.data.objects["body"]
    masters = ROOT/"BlackPrince_Master.blend"
    assert Path(bpy.data.filepath).samefile(masters) and sha(masters) == model.source_sha256
    skin = body.data.shape_keys.reference_key
    xyz = np.array([tuple(v.co) for v in skin.data])
    counts = Counter(tuple(sorted(edge)) for p in body.data.polygons for edge in p.edge_keys)
    results = {}
    for side, frame in arm.arms.items():
        axial = (xyz-frame.origin) @ frame.axis
        rho = np.linalg.norm(xyz-frame.origin-axial[:, None]*frame.axis, axis=1)
        zones = {"elbow": (abs(axial)<.063)&(rho<.072),
                 "forearm": (axial>.025)&(axial<frame.length-.01)&(rho<.072)}
        rec = {}
        names = {g.index: g.name for g in body.vertex_groups}
        for zone, mask in zones.items():
            positions = np.around(xyz[mask],6)
            rec[zone] = {"vertices": int(mask.sum()), "coincident_copy_candidates":
                         int(len(positions)-len(np.unique(positions,axis=0))),
                         "open_edge_count": int(sum(n==1 and mask[i] and mask[j] for (i,j),n in counts.items())),
                         "weight_group_use": dict(Counter(names[g.group] for i in np.flatnonzero(mask)
                              for g in body.data.vertices[int(i)].groups if g.weight>.03))}
        bone_ids = (frame.upper, frame.lower, frame.twist, frame.hand,
                    f"helper.arm_upper_s_{side[0]}")
        results[side] = {"bind_thumb_up_pronation_deg": frame.bind_pronation,
                         "hinge_rig": frame.hinge, "shaft_rig": frame.axis,
                         "forearm_length_m": frame.length, "helper_shaft_fraction": frame.mid_fraction,
                         "zones": rec, "bones": {}}
        for k in bone_ids:
            name = model.segments[k].bone
            bone = rig.pose.bones[name]
            results[side]["bones"][k] = {"bone": name,
                "parent": bone.parent.name if bone.parent else None, "head": tuple(bone.bone.head_local),
                "constraints":[c.type for c in bone.constraints], "weighted_deform":bone.bone.use_deform}
    return {"master_sha256": sha(masters), "armature_bones":len(rig.pose.bones), "sides": results,
            "active_body_modifiers":[{"name":m.name,"type":m.type,
              "preserve_volume":getattr(m,"use_deform_preserve_volume",None)}
              for m in body.modifiers if m.show_viewport],
            "shape_keys":[x.name for x in body.data.shape_keys.key_blocks],
            "rig_driver_paths":[x.data_path for x in rig.animation_data.drivers] if rig.animation_data else []}


if __name__ == "__main__":
    result = inventory()
    atomic_json(ROOT/"staging/UES-2.2/verification/rig.json",result)
    print("UES22_ARM_INVENTORY", result["armature_bones"], tuple(result["sides"]))
