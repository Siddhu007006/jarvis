"""Record actual rig, bindings and existing action identity in Blender."""
import bpy,sys,json,hashlib
from pathlib import Path

SOURCE,OUT=map(Path,sys.argv[sys.argv.index("--")+1:][:2])

def sha(data): return hashlib.sha256(data).hexdigest()
def digest(data):return sha(json.dumps(data,sort_keys=True).encode())
def matrix(m):return [list(x) for x in m]
def action_curves(action):
    ret={}
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for f in bag.fcurves:
                    ret[f"{bag.slot_handle}:{f.data_path}:{f.array_index}"]=[
                        [list(p.co),list(p.handle_left),list(p.handle_right),p.interpolation] for p in f.keyframe_points]
    return ret

def inspect(path):
    bpy.ops.wm.open_mainfile(filepath=str(path),use_scripts=False)
    rig=bpy.data.objects["Armature"]; ext=rig.data.vrm_addon_extension.vrm1.humanoid.human_bones
    mapping={getattr(k,'value',str(k)):v.node.bone_name for k,v in ext.human_bone_name_to_human_bone().items() if v.node.bone_name}
    bones={b.name:{"parent":b.parent.name if b.parent else None,"length":b.bone.length,"rest":matrix(b.bone.matrix_local),
                   "head":list(b.bone.head_local),"tail":list(b.bone.tail_local),"rotation_mode":b.rotation_mode,
                   "constraints":[(c.name,c.type,c.influence) for c in b.constraints],"deform":b.bone.use_deform}
           for b in rig.pose.bones}
    objs={}
    for o in bpy.context.scene.objects:
        if o.type!='MESH':continue
        weights={}
        for v in o.data.vertices:
            for g in v.groups:
                if g.weight>1e-7:
                    name=o.vertex_groups[g.group].name
                    weights[name]=weights.get(name,0)+1
        keys=o.data.shape_keys
        objs[o.name]={"vertex_count":len(o.data.vertices),"triangle_count":sum(len(p.vertices)-2 for p in o.data.polygons),
                      "weights":weights,"materials":[m.name for m in o.data.materials],
                      "coords":digest([list(v.co) for v in o.data.vertices]),
                      "weight_digest":digest([[(g.group,g.weight) for g in v.groups] for v in o.data.vertices]),
                      "key_list":list(keys.key_blocks.keys()) if keys else [],
                      "key_digest":digest({k.name:[list(x.co) for x in k.data] for k in keys.key_blocks}) if keys else None}
    anim={a.name:digest(action_curves(a)) for a in bpy.data.actions}
    scene=bpy.context.scene
    return {"path":str(path),"sha256":sha(path.read_bytes()),"timeline":[scene.frame_start,scene.frame_end,scene.render.fps],
            "start_saved":scene.frame_current,"active":rig.animation_data.action.name,"bones":bones,
            "mapping":mapping,"meshes":objs,"actions":anim,
            "armature_modifiers":{o.name:[(m.type,getattr(m,"use_deform_preserve_volume",None)) for m in o.modifiers]
                                  for o in scene.objects if o.type=="MESH"}}

current=inspect(SOURCE)
historical=inspect(SOURCE.parent/"trial_inner_support"/SOURCE.name)
report={"current":current,"historical_hash":historical["sha256"],
        "historical_comparison":{k:current[k]==historical[k] for k in
                                 ("timeline","active","bones","mapping","meshes","actions","armature_modifiers")}}
(OUT/"rig_discovery.json").write_text(json.dumps(report,indent=2))
print("BP8_DISCOVERY",report["historical_comparison"],flush=True)
print("BONE_DATA",[(n,b["parent"],b["head"],b["tail"]) for n,b in current["bones"].items()
                   if n in ["chest","arm_Upper_L","arm_Lower_L","hand_L","thumb1_L","middle1_L","little1_L","shoulder_L"]
                   or "palm" in n.casefold()])
print("MAPPING",current["mapping"])

