"""Read the existing weighted hair bonds and archived physics metadata."""
from collections import Counter
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.face26r2.audit import components
from BlackPrince.ues.publication import atomic_json, pinned_sources, MASTER, read, sha

OUT=ROOT/"staging/UES-2.8/verification"


def main():
    assert sha(bpy.data.filepath)==pinned_sources()[MASTER]
    rig = next(o for o in bpy.context.scene.objects if o.type=="ARMATURE")
    skin=bpy.data.objects["hair"]
    info=read(ROOT/"capabilities/ues_body_v1.json")
    canonical={s["blender_bone"]:s["id"] for s in info["segments"]}
    meshes={}
    hair_groups=Counter()
    for obj in bpy.context.scene.objects:
        if obj.type!="MESH":
            continue
        names={g.index:g.name for g in obj.vertex_groups}
        islands=[]
        if len(obj.data.vertices)>30000:
            continue
        for indices in components(obj):
            groups=Counter(names[g.group] for i in indices for g in obj.data.vertices[i].groups if g.weight>.05)
            xyz=[rig.matrix_world.inverted() @ obj.matrix_world @ obj.data.vertices[i].co for i in indices]
            islands.append({"size":len(indices),"centre":list(sum(xyz, Vector())/len(xyz)),
                            "bounds":[[round(min(p[i] for p in xyz),6) for i in range(3)],
                                      [round(max(p[i] for p in xyz),6) for i in range(3)]],"weights":dict(groups)})
            if obj==skin:
                hair_groups.update(groups)
        meshes[obj.name]={"vertices":len(obj.data.vertices),"islands":islands,
                          "materials":[s.name for s in obj.material_slots]}
    bones={}
    for b in rig.data.bones:
        if b.name not in hair_groups and not any(name in b.name.lower() for name in ("hair","ribbon")):
            continue
        bones[b.name]={"id":canonical.get(b.name),"parent":b.parent.name if b.parent else None,
                       "head":list(b.head_local),"tail":list(b.tail_local),"deform":b.use_deform,
                       "constraints":[c.type for c in rig.pose.bones[b.name].constraints],
                       "weighted_hair_vertices":hair_groups[b.name]}
    def summaries(actions):
        result={}
        for action in actions:
            matched=set()
            for layer in action.layers:
                for strip in layer.strips:
                    for bag in getattr(strip,"channelbags",()):
                        for curve in bag.fcurves:
                            matched.update(n for n in bones if n in curve.data_path and n!="head")
            if matched:
                result[action.name]=sorted(matched)
        return result
    ext=getattr(rig.data,"vrm_addon_extension",None)
    live=getattr(ext,"spring_bone1",None)
    old=getattr(getattr(ext,"vrm0",None),"secondary_animation",None)
    props={}
    for n,obj,names in (("vrm1",live,("springs","colliders","collider_groups")),
                        ("vrm0",old,("bone_groups","collider_groups"))):
        props[n]=None if obj is None else {k:len(getattr(obj,k,())) for k in names}
    ribbon_weights={k:{obj:sum(i["weights"].get(k,0) for i in data["islands"])
                       for obj,data in meshes.items()} for k in bones if k.startswith("hairribbon")}
    samples={}
    for obj in (skin,bpy.data.objects["cloth1"]):
        binding={g.index:g.name for g in obj.vertex_groups if g.name in bones}
        offsets={name:[] for name in binding.values() if name.startswith("hair") and name!="hairroot"}
        basis=rig.matrix_world.inverted() @ obj.matrix_world
        for v in obj.data.vertices:
            for g in v.groups:
                name=binding.get(g.group)
                if name in offsets and g.weight>.45:
                    point=basis @ v.co
                    offsets[name].append((point-Vector(bones[name]["head"]),g.weight))
        for name,rows in offsets.items():
            if not rows:
                continue
            rows=sorted(rows,key=lambda item:item[0].length)
            outer=rows[-max(6,len(rows)//4):]
            mean=sum((delta*w for delta,w in outer),Vector())/sum(w for _,w in outer)
            samples[name]={"object":obj.name,"sampled":len(rows),"tip_from_anchor":list(mean),
                           "outer_distance_m":rows[-1][0].length}
    print("OBJECTS",[(k,v["vertices"],len(v["islands"])) for k,v in meshes.items()])
    print("HAIR EXTENSION",list(rig.data.keys()),ext is not None)
    atomic_json(OUT/"source.json",{"schema":"mk37.ues2.hair_source/1","master_sha256":sha(bpy.data.filepath),
            "avatar_armature":rig.name,"meshes":meshes,"bones":bones,
            "hair_ribbon_weights":ribbon_weights,"vrm_physics_counts":props,
            "lever_samples":samples,
            "archived_geometry_motion":summaries(bpy.data.actions),
            "vrm_metadata_rna":ext is not None,"stored_armature_properties":list(rig.data.keys()),
            "rig_mesh_transform_error":max(abs(x-y) for a,b in zip(skin.matrix_world,rig.matrix_world)
                for x,y in zip(a,b))})


if __name__=="__main__":
    main()
