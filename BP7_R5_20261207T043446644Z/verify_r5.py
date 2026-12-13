"""Independent Blender probe for clap position, contact, protection, and renders."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

OUT, LABEL, BASELINE = sys.argv[sys.argv.index("--")+1:][:3]
OUT, BASELINE = Path(OUT), Path(BASELINE)
sys.dont_write_bytecode = True
sys.path.insert(0,str(BASELINE))
from validate import Surface, at, bvh, collisions_mesh, evaluate, palm_at, pose, SC, RIG

R4 = BASELINE/"BlackPrince_BP7_r4_Diagnostic.blend"
BUILD = json.loads((BASELINE/"build_r4.json").read_text())["clap"]
PADS = {s:np.array(v,dtype=int) for s,v in BUILD["pad_vertices"].items()}
FRAMES = (1,37,73,85,97,145,157,169,199,205,208,211,214,217,220,223,226,229,
          232,235,238,241,244,247,250,253,256,259,262,265,274,283,301,337)
VIEWS = (37,73,85,157,208,217,229,241,253,259,265,283,301)


def read_partition(surfaces):
    for name,parts in json.loads((BASELINE/"source_partitions.json").read_text()).items():
        surfaces[name].parts={k:np.asarray(v,dtype=int) for k,v in parts.items()}


def center_ray(surface,x,z):
    box=bvh(x,surface.t)
    return box.ray_cast(Vector((0,-1,z)),Vector((0,1,0)),2.)[0]


def pose_channels():
    return {p.name:list(p.head)+list(p.tail)+list(p.rotation_quaternion)+list(p.location)+list(p.scale)
            for p in RIG.pose.bones}


def identity_hash(arr):
    return hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()


def describe(surfaces):
    ext=RIG.data.vrm_addon_extension.vrm1.humanoid.human_bones
    return {"rig":{b.name:{"parent":b.parent.name if b.parent else None,"bind":[list(r) for r in b.matrix_local]}
                   for b in RIG.data.bones},
            "mapping":{getattr(k,"value",str(k)):v.node.bone_name
                       for k,v in ext.human_bone_name_to_human_bone().items()},
            "surfaces":{k:s.manifest() for k,s in surfaces.items()},
            "images":{i.name:[hashlib.sha256(f.packed_file.data).hexdigest() for f in i.packed_files]
                      for i in bpy.data.images if i.type!="RENDER_RESULT"}}


def collision_groups(surfaces,coords):
    stats=collisions_mesh(surfaces,coords)
    arm_cross=stats["body_self","body","arm_L","body","arm_R"]
    torso=[v for k,v in stats.items() if k[0]=="body_self" and k[4]=="torso"]
    clothes=[v for k,v in stats.items() if k[0]=="body_clothing"]
    hair=[v for k,v in stats.items() if k[0]=="body_hair"]
    same_arm=[v for k,v in stats.items() if k[0]=="body_self" and k[2]==k[4]]
    groups={"left_right_arm":[arm_cross],"arm_torso":torso,"body_clothing":clothes,
            "body_hair":hair,"same_arm":same_arm}
    return {k:{"pairs":sum(len(ids) for ids,_ in subset),
               "max_sampled_signed_intrusion_mm":max((depth for _,depth in subset),default=0.)}
            for k,subset in groups.items()}


def collect():
    at(1)
    surfaces={o.name:Surface(o) for o in SC.objects if o.type=="MESH"}
    read_partition(surfaces)
    body=surfaces["body"]
    manifest=describe(surfaces)
    rows=[]
    vertex_evidence={}
    for frame in range(1,338):
        at(frame)
        row={"frame":frame,"all_bones":pose_channels(),"arm_pose":pose()}
        if 199<=frame<=265 or frame in FRAMES:
            xyz={name:evaluate(s.obj) for name,s in surfaces.items()}
            bx=xyz["body"]
            row["pad_center_m"]=np.concatenate([bx[PADS[s]] for s in "LR"]).mean(axis=0).tolist()
            if 199<=frame<=265:
                row["collision"]=collision_groups(surfaces,xyz)
                row["palms"]=palm_at(body,PADS,bx)
            if frame in (217,229,241,253,265):
                z=row["pad_center_m"][2]
                row["sternum_height_y_m"]={name:float(hit.y) if (hit:=center_ray(surfaces[name],xyz[name],z)) is not None else None
                                           for name in ("body","cloth1")}
                # A fixed bust-height reference on the torso, independent of
                # where the hand happens to be in this revision.
                torso_tris = body.t[body.parts["torso"]]
                sternum = bvh(bx,torso_tris).ray_cast(Vector((0,-1,1.305)),Vector((0,1,0)),2.)[0]
                row["bust_level_torso_surface_m"]=list(sternum) if sternum is not None else None
            if frame in (1,73,85,97,157,169,265,283,301,337):
                vertex_evidence[f"body_{frame:03d}"]=bx
        rows.append(row)
    np.savez_compressed(OUT/f"{LABEL}_vertices.npz",**vertex_evidence)
    blend=Path(bpy.data.filepath)
    report={"file":str(blend),"sha256":hashlib.sha256(blend.read_bytes()).hexdigest(),"rows":rows,"manifest":manifest}
    (OUT/f"{LABEL}_audit.json").write_text(json.dumps(report,allow_nan=False,separators=(",",":")),encoding="utf-8")
    print("VERIFIED_FRAMES",LABEL,len(rows),flush=True)


def render():
    dest=OUT/"renders"/LABEL
    dest.mkdir(parents=True,exist_ok=True)
    data=bpy.data.cameras.new("R5 comparison camera")
    camera=bpy.data.objects.new("R5 comparison camera",data)
    SC.collection.objects.link(camera)
    SC.camera=camera
    data.type="ORTHO"
    data.ortho_scale=1.46
    SC.render.engine="BLENDER_WORKBENCH"
    SC.render.resolution_x=1000
    SC.render.resolution_y=910
    SC.render.resolution_percentage=100
    SC.render.image_settings.file_format="PNG"
    panel=SC.display.shading
    panel.light="STUDIO"
    panel.color_type="MATERIAL"
    panel.show_shadows=True
    panel.show_cavity=True
    panel.cavity_type="BOTH"
    center=Vector((0,-.018,1.483))
    directions={"front":(0,-1,0),"side":(1,0,0),"three_quarter":(.64,-1,.07)}
    for frame in FRAMES:
        at(frame)
        views=directions if frame in VIEWS else ("front",)
        for view in views:
            camera.location=center+4*Vector(directions[view]).normalized()
            camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
            SC.render.filepath=str(dest/f"{frame:03d}_{view}.png")
            bpy.ops.render.render(write_still=True)
    print("RENDERED",LABEL,len(FRAMES)+2*len(VIEWS),flush=True)


if __name__=="__main__":
    modifiers=sys.argv[sys.argv.index("--")+4:]
    if "renders-only" not in modifiers:
        collect()
    if "no-render" not in modifiers:
        render()

