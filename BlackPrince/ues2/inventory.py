"""Read-only Blender inventory bound to the authoritative canonical Master."""
from collections import Counter
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.ues.anatomy import INVENTORY, load_anatomy
from BlackPrince.ues.publication import atomic_json, read, sha

EVIDENCE = ROOT/"staging/UES-2.0/verification"
MANIFEST = read(INVENTORY)

# Missing work is explicit for every canonical body region, even without bones.
GAPS = {
    "root_pelvis":("articulation","joint_coupling","physical_simulation","sensory_feedback"),
    "torso":("articulation","joint_coupling","deformation","expression_control"),
    "neck_head":("articulation","joint_coupling","deformation","sensory_feedback"),
    "face":("expression_control","joint_coupling","deformation","sensory_feedback"),
    "shoulder":("articulation","joint_coupling","deformation","physical_simulation"),
    "arm":("articulation","joint_coupling","deformation","physical_simulation"),
    "hand":("articulation","joint_coupling","deformation","sensory_feedback","physical_simulation"),
    "leg":("articulation","joint_coupling","deformation","physical_simulation"),
    "foot":("articulation","joint_coupling","deformation","sensory_feedback","physical_simulation"),
    "hair":("secondary_motion","physical_simulation","deformation"),
    "garment":("secondary_motion","physical_simulation","deformation"),
    "accessory":("secondary_motion","physical_simulation"),
}


def mesh_inventory(obj, bone_names):
    mesh = obj.data
    mesh.calc_loop_triangles()
    group_names = {g.index:g.name for g in obj.vertex_groups}
    bound = Counter()
    total,unweighted = [],0
    for vert in mesh.vertices:
        members = [g for g in vert.groups if g.weight>0 and group_names[g.group] in bone_names]
        bound.update(group_names[g.group] for g in members)
        if members:
            total.append(sum(g.weight for g in members))
        else:
            unweighted += 1
    shapes = mesh.shape_keys
    animation = shapes.animation_data if shapes else None
    return {"vertices":len(mesh.vertices),"triangles":len(mesh.loop_triangles),"edges":len(mesh.edges),
            "materials":[m.name for m in mesh.materials if m],
            "modifiers":[{"name":m.name,"type":m.type,"viewport":m.show_viewport,
                          "preserve_volume":getattr(m,"use_deform_preserve_volume",None)}
                         for m in obj.modifiers],
            "positive_bone_group_memberships":sum(bound.values()),"weighted_groups":dict(sorted(bound.items())),
            "vertices_without_positive_bone_weight":unweighted,
            "observed_weight_sums":[min(total),max(total)] if total else None,
            "shape_keys":[k.name for k in shapes.key_blocks] if shapes else [],
            "shape_driver_paths":[d.data_path for d in animation.drivers] if animation else []}


def main():
    master = ROOT/"BlackPrince_Master.blend"
    anatomy = load_anatomy()
    assert sha(master)==anatomy.source_sha256
    bpy.ops.wm.open_mainfile(filepath=str(master),load_ui=False,use_scripts=False)
    rig = bpy.data.objects[MANIFEST["source"]["armature"]]
    assert len(rig.data.bones)==len(anatomy.segments)==166
    regions = {}
    for region,label in MANIFEST["regions"].items():
        rows = [b for b in MANIFEST["segments"] if b["region"]==region]
        regions[region] = {"label":label,"mapped":len(rows),"classes":dict(Counter(b["kind"] for b in rows)),
            "weighted_bone_ids":[b["id"] for b in rows if b["weighted_mesh_vertices"]],
            "diagnostic_actuators":[b["id"] for b in rows if b["id"] in anatomy.preview],
            "region_capabilities_requiring_characterization":GAPS[region],
            "qualified_anatomy":False,"inventory_source":"canonical binding reconciled against Master"}
    meshes = {o.name:mesh_inventory(o,rig.data.bones.keys()) for o in bpy.context.scene.objects if o.type=="MESH"}
    for row in MANIFEST["segments"]:
        bone = rig.data.bones[row["blender_bone"]]
        assert (bone.head_local-Vector(row["head_rig_m"])).length<2e-6
        for obj,count in row["weighted_mesh_vertices"].items():
            assert meshes[obj]["weighted_groups"][bone.name]==count
    data = {"schema":"mk37.ues2.inventory/1","master_sha256":sha(master),"blender":bpy.app.version_string,
        "canonical_sha256":sha(INVENTORY),"regions":regions,"meshes":meshes,
        "bone_count":len(rig.data.bones),"pose_constraints":sum(len(b.constraints) for b in rig.pose.bones),
        "humanoid_counts":{k:len(v) for k,v in MANIFEST["humanoid"].items()},
        "existing_expressions":MANIFEST["expressions"],"spring_metadata":MANIFEST["secondary"],
        "legacy_joint_controls":[b["id"] for b in MANIFEST["segments"] if b["existing_diagnostic_controls"]]}
    assert sha(master)==anatomy.source_sha256
    atomic_json(EVIDENCE/"inventory.json",data)
    print("UES20_INVENTORY",len(regions),len(meshes),len(rig.data.bones),flush=True)


if __name__=="__main__":
    main()
