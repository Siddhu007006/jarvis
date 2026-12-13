"""Supplemental baked glTF clip and independent generic glTF importer test."""
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

import bpy

ARGS=sys.argv[sys.argv.index("--")+1:]
OUT, PHASE=ARGS[:2]
LABEL=ARGS[2] if len(ARGS)>2 else "r3"
OUT=Path(OUT)
CLIP=OUT/f"BlackPrince_BP7_{LABEL}_Playback.glb"
KEYS=(1,19,37,73,85,97,145,157,217,223,229,241,253,265,283,301,337)


def merge_tracks(path):
    """Keep one simultaneously playable clip, preserving all binary samples."""
    data=path.read_bytes()
    magic,version,length,size,tag=struct.unpack_from("<4sIIII",data)
    if (magic,version,length,tag)!=(b"glTF",2,len(data),0x4e4f534a):
        raise ValueError("Unexpected GLB encoding")
    model=json.loads(data[20:20+size])
    clip={"name":"Black Prince BP7 — Playback","samplers":[],"channels":[]}
    used=set()
    for track in model["animations"]:
        start=len(clip["samplers"])
        clip["samplers"].extend(track["samplers"])
        for channel in track["channels"]:
            target=channel["target"]
            key=(target["node"],target["path"])
            if key in used:
                raise ValueError(f"Animation tracks overlap: {key}")
            used.add(key)
            clip["channels"].append({**channel,"sampler":start+channel["sampler"]})
    if not {"weights","rotation"} <= {path for _,path in used}:
        raise ValueError("Expected both object rotation and morph animation")
    model["animations"]=[clip]
    payload=json.dumps(model,separators=(",",":"),ensure_ascii=True).encode()
    payload+=b" "*((-len(payload))%4)
    binary=data[20+size:]
    path.write_bytes(struct.pack("<4sIIII",magic,2,20+len(payload)+len(binary),len(payload),tag)+payload+binary)


def main():
    if PHASE=="export":
        bpy.context.scene.frame_set(1)
        bpy.ops.object.select_all(action="DESELECT")
        for obj in bpy.context.scene.objects:
            if obj.type in {"ARMATURE","MESH"}:
                obj.select_set(True)
        bpy.context.view_layer.objects.active=bpy.data.objects["Armature"]
        result=bpy.ops.export_scene.gltf(filepath=str(CLIP),export_format="GLB",use_selection=True,
                            export_animations=True,export_animation_mode="SCENE",export_frame_range=True,
                            export_frame_step=1,export_force_sampling=True,export_current_frame=False,
                            export_morph=True,export_morph_animation=True,export_morph_normal=False,
                            export_try_sparse_sk=True,export_extras=True)
        if result!={"FINISHED"}:
            raise RuntimeError(f"glTF export failed: {result}")
        merge_tracks(CLIP)
        print("GLTF_EXPORT_OK",CLIP,flush=True)
        return
    if PHASE!="import":
        raise ValueError(PHASE)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    result=bpy.ops.import_scene.gltf(filepath=str(CLIP))
    arm=next(o for o in bpy.context.scene.objects if o.type=="ARMATURE")
    schedules={}
    # Generic import stores the chosen animation either as an active action
    # or as the first NLA strip. Report both and evaluate the resulting scene.
    for obj in bpy.context.scene.objects:
        for name,idblock in ((obj.name,obj),(obj.name+" shape keys",
                           obj.data.shape_keys if obj.type=="MESH" else None)):
            if idblock and idblock.animation_data:
                anim=idblock.animation_data
                schedules[name]={"action":anim.action.name if anim.action else None,
                                 "nla_tracks":[n.name for n in anim.nla_tracks]}
    rows=[]
    for frame in range(1,338):
        bpy.context.scene.frame_set(frame)
        bpy.context.view_layer.update()
        q=arm.pose.bones["arm_Upper_L"].matrix.to_quaternion().normalized()
        morph={k.name:k.value for o in bpy.context.scene.objects
               if o.type=="MESH" and o.data.shape_keys for k in o.data.shape_keys.key_blocks
               if k.name.startswith("BP7_joint_corrective_") and abs(k.value)>.00001}
        rows.append({"frame":frame,"upper_L_q":list(q),"active_morphs":morph,
                     "left_wrist":list(arm.pose.bones["hand_L"].head)})
    q0=rows[0]["upper_L_q"]
    span=max(math.degrees(2*math.acos(min(1,abs(sum(a*b for a,b in zip(q0,row["upper_L_q"])))))) for row in rows)
    report={"sha256":hashlib.sha256(CLIP.read_bytes()).hexdigest(),"result":sorted(result),
            "scene_fps":bpy.context.scene.render.fps, "schedules":schedules,
            "max_left_upper_arm_animation_deg":span,
            "corrective_active_frame_count":sum(bool(row["active_morphs"]) for row in rows),
            "frames_exercised":len(rows),"selected_frames":[r for r in rows if r["frame"] in KEYS]}
    report_path="gltf_playback.json" if LABEL=="r3" else f"gltf_playback_{LABEL}.json"
    (OUT/report_path).write_text(json.dumps(report,indent=2))
    print("GLTF_PLAYBACK",span,report["corrective_active_frame_count"],flush=True)
    if result!={"FINISHED"} or span<15 or report["corrective_active_frame_count"]<30:
        raise RuntimeError("glTF import did not exercise both skeleton and morph animation")


if __name__=="__main__":
    main()

