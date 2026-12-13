"""Exercise the actual VRM add-on in an independent Blender process."""
import hashlib
import json
import struct
import sys
from pathlib import Path

import bpy

OUT, LABEL, PHASE = sys.argv[sys.argv.index("--") + 1:][:3]
OUT = Path(OUT)
EXPORT = OUT / f"BlackPrince_BP7_{LABEL}.vrm"


def model_manifest(armature):
    ext=armature.data.vrm_addon_extension
    if str(ext.spec_version).startswith("1"):
        vrm=ext.vrm1
        mapping={getattr(key,"value",str(key)):slot.node.bone_name
                 for key,slot in vrm.humanoid.human_bones.human_bone_name_to_human_bone().items()
                 if slot.node.bone_name}
        expr={key:len(value.morph_target_binds) for key,value in vrm.expressions.all_name_to_expression_dict().items()}
    else:
        vrm=ext.vrm0
        mapping={slot.bone:slot.node.bone_name for slot in vrm.humanoid.human_bones if slot.node.bone_name}
        expr={g.name:len(g.binds) for g in vrm.blend_shape_master.blend_shape_groups}
    meshes={}
    for obj in bpy.context.scene.objects:
        if obj.type=="MESH":
            keys=obj.data.shape_keys
            meshes[obj.name]={"vertices":len(obj.data.vertices),"shape_keys":list(keys.key_blocks.keys()) if keys else [],
                              "materials":[slot.material.name for slot in obj.material_slots if slot.material]}
    return {"spec_version":str(ext.spec_version),"mapping":mapping,"expression_bind_counts":expr,"meshes":meshes}


def exported_glb():
    data=EXPORT.read_bytes()
    magic,version,length,size,tag=struct.unpack_from("<4sIIII",data)
    if (magic,version,length,tag)!=(b"glTF",2,len(data),0x4e4f534a):
        raise ValueError("The exporter did not produce a valid binary glTF header")
    d=json.loads(data[20:20+size])
    nodes=d.get("nodes",[])
    vrm=d["extensions"].get("VRMC_vrm") or d["extensions"].get("VRM")
    if not vrm:
        raise ValueError("The exporter did not preserve a recognized VRM extension")
    targets={m.get("name",str(i)):m.get("extras",{}).get("targetNames",[]) for i,m in enumerate(d["meshes"])}
    animations=[]
    for a in d.get("animations",[]):
        counts={}
        morph_nodes=set()
        for c in a["channels"]:
            path=c["target"]["path"]
            counts[path]=1+counts.get(path,0)
            if path=="weights":
                n=nodes[c["target"]["node"]]
                morph_nodes.add(n.get("name",""))
        access=[d["accessors"][s["input"]] for s in a["samplers"]]
        animations.append({"name":a.get("name"),"channels":counts,"morph_nodes":sorted(morph_nodes),
                           "max_key_samples":max(p["count"] for p in access),
                           "max_time_s":max(p.get("max",[0])[0] for p in access)})
    return {"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data),
            "extensions_used":d.get("extensionsUsed",[]),"extensions_required":d.get("extensionsRequired",[]),
            "animation_tracks":animations, "morph_target_names":targets,
            "images":len(d.get("images",[])), "skins":len(d.get("skins",[]))}


def main():
    if PHASE=="export":
        source=bpy.data.objects["Armature"]
        report={"before_export":model_manifest(source),"blender":bpy.app.version_string}
        bpy.context.scene.frame_set(1)
        # Export only the active motion. Keep inactive source actions in the .blend.
        active={ob.animation_data.action for ob in bpy.context.scene.objects if ob.animation_data and ob.animation_data.action}
        active.update(ob.data.shape_keys.animation_data.action for ob in bpy.context.scene.objects
                      if ob.type=="MESH" and ob.data.shape_keys and ob.data.shape_keys.animation_data and ob.data.shape_keys.animation_data.action)
        for action in list(bpy.data.actions):
            if action not in active:
                # This is an export-only process. Remove inactive motion from the
                # in-memory scene so the deliverable carries only the audited clip.
                bpy.data.actions.remove(action)
        bpy.ops.object.select_all(action="DESELECT")
        for obj in bpy.context.scene.objects:
            if obj.type in {"ARMATURE","MESH"}:
                obj.select_set(True)
        bpy.context.view_layer.objects.active=source
        result=bpy.ops.export_scene.vrm(filepath=str(EXPORT),armature_object_name=source.name,
                                        export_only_selections=True,enable_advanced_preferences=True,export_all_influences=False,
                                        export_gltf_animations=True,export_try_sparse_sk=True,
                                        ignore_warning=True,use_addon_preferences=False)
        report["operator_result"]=sorted(result)
        if "FINISHED" not in result:
            raise RuntimeError(f"VRM export did not finish: {result}")
        report["binary"]=exported_glb()
        (OUT/f"vrm_export_{LABEL}.json").write_text(json.dumps(report,indent=2))
    elif PHASE=="import":
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete(use_global=False)
        before=exported_glb()
        result=bpy.ops.import_scene.vrm(filepath=str(EXPORT),extract_textures_into_folder=False,use_addon_preferences=False)
        armatures=[o for o in bpy.context.scene.objects if o.type=="ARMATURE"]
        report={"operator_result":sorted(result),"armatures":len(armatures),"binary":before}
        if len(armatures)!=1 or "FINISHED" not in result:
            raise RuntimeError(f"VRM re-import failed: {result}, {len(armatures)} armatures")
        report["after_import"]=model_manifest(armatures[0])
        exported=json.loads((OUT/f"vrm_export_{LABEL}.json").read_text())
        original=exported["before_export"]
        report["humanoid_mapping_names_preserved"]=original["mapping"]==report["after_import"]["mapping"]
        report["expression_bind_counts_preserved"]=original["expression_bind_counts"]==report["after_import"]["expression_bind_counts"]
        track=[]
        imported=armatures[0]
        for f in (1,37,73,85,217,229,253,283,301,337):
            bpy.context.scene.frame_set(f)
            bpy.context.view_layer.update()
            p=imported.pose.bones.get(report["after_import"]["mapping"].get("leftUpperArm",""))
            track.append({"frame":f,"left_upper_arm":list(p.matrix.to_quaternion()) if p else None,
                          "active_morphs":{o.name:{k.name:round(k.value,5) for k in o.data.shape_keys.key_blocks
                                             if k.name.startswith("BP7_joint_corrective_") and k.value>1e-4}
                                          for o in bpy.context.scene.objects if o.type=="MESH" and o.data.shape_keys}})
        report["reimport_timeline_samples"]=track
        report["reimport_has_active_action"]=bool(imported.animation_data and imported.animation_data.action)
        (OUT/f"vrm_import_{LABEL}.json").write_text(json.dumps(report,indent=2))
    else:
        raise ValueError(PHASE)
    print("BP7_VRM",LABEL,PHASE,"FINISHED",flush=True)


if __name__=="__main__":
    main()

