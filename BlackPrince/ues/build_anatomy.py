"""Build a deterministic anatomical manifest from the pinned Master in Blender."""
import hashlib
import json
from pathlib import Path
import re
import sys

import bpy

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "BlackPrince_Master.blend"
ORIGINAL = ROOT / "verification/BlackPrince_hands_test_2.inventory.json"
BINDING = ROOT / "movement_lab/binding.json"
DESTINATION = ROOT / "capabilities/ues_body_v1.json"
sys.path.insert(0,str(ROOT/"movement_lab"))
from black_prince_movement_lab.motion import JOINT_LABELS, LIMITS

REGIONS = {
    "root_pelvis":"Root and pelvis", "torso":"Spine, chest and respiration",
    "neck_head":"Head and neck", "face":"Face, eyes, jaw and tongue",
    "shoulder":"Shoulder girdle", "arm":"Upper arms, elbows and forearms", "hand":"Wrists and fingers",
    "leg":"Hips, thighs and knees", "foot":"Ankles, feet and toes",
    "hair":"Hair and scalp", "garment":"Clothing and ribbons", "accessory":"Other helper and accessory bones"
}
PREVIEW = {"chest","spine","neck","head",*(s+j for s in ("left","right") for j in
          ("UpperArm","UpperLeg","Hand","Foot","IndexProximal"))}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def slug(name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])","_",name).lower().replace(".","_")


def classify(name, role):
    if name in ("root","hips"):
        return "root_pelvis","skeletal_segment"
    if name in ("spine","chest") or name.startswith("breasts"):
        return "torso","skeletal_segment" if role else "deformation_helper"
    if name in ("neck","head"):
        return "neck_head","skeletal_segment"
    if name.startswith(("eye","tongue")):
        return "face","skeletal_segment" if role or name=="tongue" else "deformation_helper"
    if name.startswith("hair"):
        return "hair","secondary_motion_helper"
    if name.startswith(("skirt","skirf","chestribbon")):
        return "garment","secondary_motion_helper"
    if name.startswith(("ArmIK","leg_footIK","leg_toseIK")):
        return ("arm" if name.startswith("Arm") else "foot"),"historical_control_helper"
    if name.startswith("shoulder"):
        return "shoulder","skeletal_segment"
    if name.startswith("arm_"):
        return "arm","skeletal_segment" if role else "twist_helper"
    if name.startswith(("hand","thumb","index","middle","ring","little")):
        return "hand","skeletal_segment"
    if name.startswith(("leg_foot","leg_tose")):
        return "foot","skeletal_segment"
    if name.startswith("leg_"):
        return "leg","skeletal_segment" if role else "deformation_helper"
    return "accessory","accessory_helper"


def xyz(value):
    return [float(x) for x in value]


def transform(matrix):
    q = matrix.to_quaternion().normalized()
    return {"position_m":xyz(matrix.translation),"orientation_xyzw":[q.x,q.y,q.z,q.w]}


def legacy_modes(name):
    stem = name.removesuffix("_L").removesuffix("_R")
    keys = {"shoulder":("elev","pro"),"arm_Upper":("abd","flex","horiz","roll"),
            "arm_Lower":("elbow","twist"),"hand":("wrist","dev","cup","curl","opp")}.get(stem,())
    if stem in LIMITS and stem.startswith(("thumb","index","middle","ring","little")):
        keys = (stem,stem[:-1]+"_spread") if stem.endswith("1") else (stem,)
        if stem=="thumb1":
            keys += ("thumb_roll",)
    return [{"control":key,"label":JOINT_LABELS[key],"software_range":list(LIMITS[key][:2]),
             "unit":"ratio" if key in {"curl","opp"} else "deg",
             "status":"DIAGNOSTIC ONLY","source":"movement_lab/black_prince_movement_lab/motion.py"}
            for key in keys]


def main():
    pinned = json.loads(BINDING.read_text(encoding="utf-8"))
    from_backup = ROOT / "backups/sources/BlackPrince_hands_test_2.blend"
    history = json.loads(ORIGINAL.read_text(encoding="utf-8"))
    if sha(MASTER)!=pinned["master"] or sha(from_backup)!=history["sha256"]:
        raise ValueError("Master or historical VRM source differs from its verified identity")
    bpy.ops.wm.open_mainfile(filepath=str(MASTER),load_ui=False,use_scripts=False)
    rig = bpy.data.objects["Armature"]
    if set(rig.data.bones.keys())!=set(history["bones"]):
        raise ValueError("Rest hierarchy differs from the accepted source")
    vrm = history["vrm"]
    role_by_name = {name:role for role,name in vrm["humanoid_vrm1"].items()}
    ids = {}
    segments = []
    # Blender collection order is parent-first for this file. Validate rather than assume it.
    meshes = [ob for ob in bpy.context.scene.objects if ob.type=="MESH"]
    bound = {}
    for mesh in meshes:
        names = [group.name for group in mesh.vertex_groups]
        for vertex in mesh.data.vertices:
            for group in vertex.groups:
                if group.weight>0.:
                    key = names[group.group],mesh.name
                    bound[key] = bound.get(key,0)+1
    for bone in rig.data.bones:
        old = history["bones"][bone.name]
        parent = bone.parent
        parent_name = parent.name if parent else None
        if old["parent"]!=parent_name or any(abs(x-y)>1e-6 for row,record in
                zip(bone.matrix_local,old["rest"]) for x,y in zip(row,record)):
            raise ValueError(f"Baseline differs at {bone.name}")
        role = role_by_name.get(bone.name)
        region,kind = classify(bone.name,role)
        joint_id = ("joint." if kind=="skeletal_segment" else "helper.") + slug(role or bone.name)
        ids[bone.name] = joint_id
        local = parent.matrix_local.inverted() @ bone.matrix_local if parent else bone.matrix_local
        if any(abs(s-1.)>1e-5 for s in local.to_scale()):
            raise ValueError(f"Nonrigid bind transform at {bone.name}")
        segments.append({
            "id":joint_id,"blender_bone":bone.name,"parent":ids[parent.name] if parent else None,
            "region":region,"kind":kind,"length_m":float(bone.length),
            "head_rig_m":xyz(bone.head_local),"tail_rig_m":xyz(bone.tail_local),"parent_rest":transform(local),
            "local_axes_in_rig":[xyz(bone.matrix_local.to_3x3().col[i]) for i in range(3)],
            "anatomical_joint_axes":None,"anatomical_dof":None,"anatomical_limits_rad":None,
            "limits_provenance":"UNMEASURED; legacy slider ranges are diagnostic",
            "qualification":"NOT QUALIFIED","preview_actuation":"orientation" if role in PREVIEW else "none",
            "preview_rotation_dof":["X","Y","Z"] if role in PREVIEW else [],
            "existing_diagnostic_controls":legacy_modes(bone.name),
            "uses_deform_flag":bool(bone.use_deform),
            "weighted_mesh_vertices":{mesh.name:bound[(bone.name,mesh.name)] for mesh in meshes
                                     if (bone.name,mesh.name) in bound},
            "pose_rotation_mode":rig.pose.bones[bone.name].rotation_mode,
            "physical_proxy":{"geometry":"line_segment_only","radius_m":None,"mass_kg":None}
        })
    landmarks = []
    for side in ("L","R"):
        for label,bone_name,bone_to_sample,fraction in (
            ("palm","hand","middle1",.55),("index_tip","index3","index3",1.),("toe_tip","leg_tose","leg_tose",1.),
            ("ankle","leg_foot","leg_foot",0.),("elbow","arm_Lower","arm_Lower",0.)):
            bone = rig.data.bones[f"{bone_name}_{side}"]
            sample = rig.data.bones[f"{bone_to_sample}_{side}"]
            tip = (bone.head_local.lerp(sample.head_local,fraction) if label=="palm"
                   else sample.head_local.lerp(sample.tail_local,fraction))
            landmarks.append({"id":f"{label}.{side.lower()}","segment":ids[bone.name],
                 "local_offset_m":xyz(bone.matrix_local.inverted() @ tip),
                 "provenance":"skeletal landmark from Master in bind pose","contact_qualified":False})
    shapes = {m.name:list(m.data.shape_keys.key_blocks.keys()) for m in meshes if m.data.shape_keys}
    for name in shapes:
        if set(shapes[name])!=set(history["meshes"][name]["morphs"]):
            raise ValueError(f"Shape names differ from the verified VRM metadata for {name}")
    shape_catalog = {}
    for m in meshes:
        if m.name in shapes:
            shape_catalog[m.name] = [{"name":k,"role":("basis" if k=="Basis" else
                                  "authored_corrective" if k.startswith("BP7") else "visual_shape")}
                                 for k in shapes[m.name]]
    manifest = {
        "schema":"mk37.ues.anatomy/1",
        "source":{"master_sha256":sha(MASTER),"compatible_source_sha256":history["sha256"],
                  "humanoid_and_expression_metadata":"verification/BlackPrince_hands_test_2.inventory.json",
                  "mapping_evidence_sha256":sha(ORIGINAL),
                  "blender":bpy.app.version_string,
                  "armature":"Armature","rig_to_scene_matrix_rows":[xyz(row) for row in rig.matrix_world]},
        "coordinates":{"space":"rig_m","handedness":"right","up":"+Z","forward":"-Y","distance":"m","angles":"rad",
                       "quaternion":"xyzw","local_delta":"rest_then_delta"},
        "regions":REGIONS,"segments":segments,
        "humanoid":{version:{role:ids[bone] for role,bone in vrm[key].items()}
                  for version,key in (("vrm1","humanoid_vrm1"),("vrm0","humanoid_vrm0"))},
        "shape_keys":shape_catalog,
        "expressions":{"vrm1":vrm["expressions_vrm1"],"vrm0":vrm["expression_groups_vrm0"],"look_at":vrm["look_at"]},
        "secondary":{"springs_vrm1":vrm["springs_vrm1"],"colliders_vrm1":vrm["colliders_vrm1"],
                     "state":"helpers_present_physics_unqualified"},
        "landmarks":landmarks,
        "pose_references":{"bind":"source armature rest matrices",
                           "retarget_calibration":None,"runtime_idle":None,
                           "authored_reset":{"action":"BP7 Upper Limb Motion","frame":1}},
        "capabilities":{
            "existing":["full visual skeleton and skinning","authored R6 playback","facial shapes and VRM expression mappings",
                        "inspection in all regions","deterministic rotation preview for listed segments"],
            "approximated":["skeletal landmark contact anchors","engineering preview rotation envelope",
                            "legacy thumb opposition and cupping diagnostics"],
            "missing":["qualified anatomical axes or joint limits","independent scapula and jaw axes",
                       "qualified foot support, physiological actuators and whole-body dynamics","calibrated collision shapes"],
            "unsupported":["direct command of deform helpers or accessories","physical forces, soft-tissue simulation and balance",
                           "runtime hair or cloth dynamics for this asset","authoritative semantic movement generation"]
        }
    }
    output = Path(sys.argv[sys.argv.index("--")+1]) if "--" in sys.argv else DESTINATION
    output.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    print(f"UES_ANATOMY {len(segments)} segments, {len(role_by_name)} VRM 1 mappings, {len(landmarks)} landmarks")


if __name__=="__main__":
    main()

