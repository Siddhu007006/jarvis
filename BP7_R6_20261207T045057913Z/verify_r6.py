"""Independently reopen R5/R6 and prove the shoulder-only deformation scope."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

R5,R6,OUT=map(Path,sys.argv[sys.argv.index("--")+1:][:3])
BUILD=json.loads((OUT/"build.json").read_text())
PREFIX="BP7_R6_Armhole_"
IDS=tuple(i for side in ("L","R") for i in BUILD["allowed_body_vertex_ids"][side])
RIMS=BUILD["rim_pairs"]
FRAMES=range(1,338)
EPSILON=1e-7


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def vector_field(seq, name, width, dtype=np.float32):
    a=np.empty(len(seq)*width,dtype=dtype)
    seq.foreach_get(name,a)
    return a.reshape(-1,width)


def stable_sha(value):
    return digest(json.dumps(value,sort_keys=True,ensure_ascii=True).encode())


def get_vertices(obj):
    return vector_field(obj.data.vertices,"co",3)


def animations():
    actions={}
    for action in bpy.data.actions:
        curves={}
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for fc in bag.fcurves:
                        if fc.data_path.startswith(f'key_blocks["{PREFIX}'):
                            continue
                        k=f"{bag.slot_handle}:{fc.data_path}:{fc.array_index}"
                        curves[k]=[(list(p.co),list(p.handle_left),list(p.handle_right),p.interpolation,
                                    p.handle_left_type,p.handle_right_type) for p in fc.keyframe_points]
        actions[action.name]=stable_sha(curves)
    return actions


def state(meshes,rig):
    out={}
    for obj in meshes:
        m=obj.data
        surface={
            "base_vertices":digest(get_vertices(obj).tobytes()),
            "loop_vertices":digest(vector_field(m.loops,"vertex_index",1,np.int32).tobytes()),
            "poly_len":digest(vector_field(m.polygons,"loop_total",1,np.int32).tobytes()),
            "material_slot_indices":digest(vector_field(m.polygons,"material_index",1,np.int32).tobytes()),
            "material_names":[mat.name for mat in m.materials],
            "uv_layers":{uv.name:digest(vector_field(uv.uv,"vector",2).tobytes()) for uv in m.uv_layers},
            "deform_weights":stable_sha([[(group.group,float(group.weight)) for group in v.groups] for v in m.vertices]),
            "group_names":[group.name for group in obj.vertex_groups],
            "old_keys":{},
        }
        if m.shape_keys:
            for k in m.shape_keys.key_blocks:
                if not k.name.startswith(PREFIX):
                    surface["old_keys"][k.name]=digest(vector_field(k.data,"co",3).tobytes())
        out[obj.name]=surface
    return {"meshes":out,"rig":stable_sha([(b.name,b.parent.name if b.parent else None,b.use_deform,
                                           [list(row) for row in b.matrix_local]) for b in rig.data.bones]),
            "actions":animations(),
            "material_images":{im.name:[digest(f.packed_file.data) for f in im.packed_files]
                               for im in bpy.data.images if im.type!="RENDER_RESULT"}}


def at(frame):
    bpy.context.scene.frame_set(frame)
    bpy.context.view_layer.update()


def snapshot(meshes,rig,body,mask,triangles):
    dg=bpy.context.evaluated_depsgraph_get()
    geometry={obj.name:get_vertices(obj.evaluated_get(dg)) for obj in meshes}
    coords=geometry["body"]
    poses=digest(np.array([[list(row) for row in b.matrix] for b in rig.pose.bones],dtype=np.float32).tobytes())
    hashes={name:digest((xyz[mask] if name=="body" else xyz).tobytes()) for name,xyz in geometry.items()}
    segments={s: (coords[[i for i,_ in pairs]]-geometry["cloth1"][[j for _,j in pairs]]).tolist()
             for side,pairs in RIMS.items() for s in (side,)}
    x=coords[triangles]
    normals=np.cross(x[:,1]-x[:,0],x[:,2]-x[:,0])
    return {"mesh_sha256":hashes,"pose_sha256":poses,"gaps":segments,
            "edge_points":coords[np.array(IDS)],"normals":normals}


def load(path):
    bpy.ops.wm.open_mainfile(filepath=str(path),use_scripts=False)
    rig=bpy.data.objects["Armature"]
    meshes=[o for o in bpy.context.scene.objects if o.type=="MESH"]
    body=bpy.data.objects["body"]
    mask=np.ones(len(body.data.vertices),dtype=bool)
    mask[list(IDS)]=False
    body.data.calc_loop_triangles()
    triangles=np.asarray([list(t.vertices) for t in body.data.loop_triangles if not mask[list(t.vertices)].all()])
    return meshes,rig,body,mask,triangles


def key_support(body,mask):
    keys=body.data.shape_keys
    basis=vector_field(keys.reference_key.data,"co",3)
    report={}
    for block in keys.key_blocks:
        if block.name.startswith(PREFIX):
            data=vector_field(block.data,"co",3)
            changed=np.flatnonzero(np.any(data!=basis,axis=1))
            if mask[changed].any():
                raise ValueError(f"{block.name} affects geometry outside armhole")
            report[block.name]=changed.tolist()
    return report


def main():
    hashes={"r5":digest(R5.read_bytes()),"r6":digest(R6.read_bytes())}
    if any(hashes[k]!=BUILD[k+"_sha256"] for k in hashes):
        raise ValueError("Input integrity mismatch")
    source=load(R5)
    m0=state(*source[:2])
    reference=[]
    for i in FRAMES:
        at(i)
        reference.append(snapshot(*source))
    candidate=load(R6)
    m1=state(*candidate[:2])
    manifest={k:m0[k]==m1[k] for k in m0}
    support=key_support(candidate[2],candidate[3])
    rows=[]
    for frame,base in zip(FRAMES,reference):
        at(frame)
        actual=snapshot(*candidate)
        if actual["mesh_sha256"]!=base["mesh_sha256"] or actual["pose_sha256"]!=base["pose_sha256"]:
            raise ValueError(f"Protected geometry or a bone changed at frame {frame}")
        displacement=np.linalg.norm(actual["edge_points"]-base["edge_points"],axis=1)
        before=np.linalg.norm(base["normals"],axis=1)
        after=np.linalg.norm(actual["normals"],axis=1)
        keep=(before>1e-9)&(after>1e-9)
        dot=np.sum(actual["normals"][keep]*base["normals"][keep],axis=1)
        angle=np.arccos(np.clip(dot/(after[keep]*before[keep]),-1,1))
        row={"frame":frame,"untouched_geometry_matches":True,"all_pose_matrices_match":True,
             "max_allowed_vertex_movement_mm":float(np.max(displacement)*1000),
             "rim_gap_before_mm":{s:(np.linalg.norm(v,axis=1)*1000).tolist() for s,v in base["gaps"].items()},
             "rim_gap_after_mm":{s:(np.linalg.norm(v,axis=1)*1000).tolist() for s,v in actual["gaps"].items()},
             "max_patch_face_normal_change_deg":float(np.degrees(np.max(angle))),
             "patch_faces_reversed":int(np.count_nonzero(dot<0)),
             "new_degenerate_patch_faces":int(np.count_nonzero((before>1e-9)&(after<=1e-9)))}
        rows.append(row)
    report={"hashes":hashes,"manifest":manifest,"sparse_key_support":support,"frames_checked":len(rows),
            "exact_neutral_geometry":all(rows[i-1]["max_allowed_vertex_movement_mm"]==0. for i in (1,337)),
            "rows":rows}
    (OUT/"verification.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    if not all(manifest.values()) or not report["exact_neutral_geometry"] or not support:
        raise ValueError("R6 changed protected manifest, or a neutral pose moved")
    print("PASS_R6_337",len(rows),"armhole key count",len(support),"manifest",manifest,flush=True)


if __name__=="__main__":
    main()

