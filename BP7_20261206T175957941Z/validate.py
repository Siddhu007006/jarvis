"""Independently reopen a Black Prince blend. Measure all timeline frames and render selected poses."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT, LABEL = sys.argv[sys.argv.index("--") + 1:][:2]
OUT = Path(OUT).resolve()
FILE = Path(bpy.data.filepath)
SC = bpy.context.scene
RIG = bpy.data.objects["Armature"]
SIDE = ("L", "R")
RENDERS = (1, 37, 73, 85, 97, 145, 157, 169, 208, 217, 223, 229, 235, 241, 253, 265, 274, 283, 301, 337)
CONTACT = {229, 253, 265}
SOURCE = "source"


def at(frame):
    SC.frame_set(frame)
    bpy.context.view_layer.update()


def vecs(seq, prop="co"):
    buffer = np.empty(len(seq) * 3, dtype=np.float32)
    seq.foreach_get(prop, buffer)
    return buffer.reshape(-1, 3)


def bone(name, side):
    return RIG.pose.bones[f"{name}_{side}"]


def hash_array(x):
    return hashlib.sha256(np.ascontiguousarray(x).tobytes()).hexdigest()


def quat_delta(a,b):
    q = sum(x*y for x,y in zip(a,b))
    return math.degrees(2*math.acos(min(1., abs(q))))


def evaluate(obj):
    ob = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ob.to_mesh()
    try:
        if len(mesh.vertices) != len(obj.data.vertices):
            raise ValueError(f"Evaluated vertex count changed: {obj.name}")
        m = np.array(ob.matrix_world)
        return vecs(mesh.vertices) @ m[:3,:3].T + m[:3,3]
    finally:
        ob.to_mesh_clear()


def bvh(x,t):
    return BVHTree.FromPolygons(x.tolist(), t.tolist(), all_triangles=True) if len(t) else None


class Surface:
    def __init__(self, obj):
        self.obj = obj
        self.ref = evaluate(obj)
        obj.data.calc_loop_triangles()
        self.t = np.array([tuple(t.vertices) for t in obj.data.loop_triangles])
        self.edges = np.array([tuple(e.vertices) for e in obj.data.edges])
        if not len(self.t):
            raise ValueError(obj.name)
        self.w = [{obj.vertex_groups[g.group].name:g.weight for g in v.groups} for v in obj.data.vertices]
        self.parts = {}
        weights = []
        for side in SIDE:
            w = np.array([sum(value for name,value in row.items()
                              if name.endswith("_"+side) and name.startswith(("arm_","hand","thumb","index","middle","ring","little")))
                          for row in self.w])
            weights.append(w)
        weights = np.stack(weights,axis=1)
        self.parts["arm_L"] = np.flatnonzero((weights[:,0][self.t] > .60).all(axis=1))
        self.parts["arm_R"] = np.flatnonzero((weights[:,1][self.t] > .60).all(axis=1))
        self.parts["torso"] = np.flatnonzero((weights.max(axis=1)[self.t] < .36).all(axis=1))
        self.parts["all"] = np.arange(len(self.t))
        _, seam = np.unique(np.round(self.ref/.000002).astype(int),axis=0,return_inverse=True)
        self.seam = seam.ravel()[self.t]
        lens = np.linalg.norm(self.ref[self.edges[:,0]] - self.ref[self.edges[:,1]],axis=1)
        self.local_edges = {}
        for kind, bone_name, radial in (("shoulder","arm_Upper",.075), ("elbow","arm_Lower",.070)):
            for side in SIDE:
                origin = np.asarray(bone(bone_name,side).head)
                zone = np.linalg.norm(self.ref-origin,axis=1)<radial
                active = zone[self.edges].any(axis=1)&(lens>.000015)
                self.local_edges[f"{kind}_{side}"] = self.edges[active], lens[active]
        self.local_edges["upper_limb"] = self.edges[(weights.max(axis=1)[self.edges].max(axis=1)>.1)&(lens>.000015)], lens[(weights.max(axis=1)[self.edges].max(axis=1)>.1)&(lens>.000015)]

    def edges_at(self,x):
        report = {}
        for key,(edges,base) in self.local_edges.items():
            v = np.linalg.norm(x[edges[:,0]]-x[edges[:,1]],axis=1)/base
            if len(v):
                report[key] = {"min":float(min(v)), "max":float(max(v)),
                               "p95_fold":float(np.percentile(np.maximum(v,1/np.maximum(v,1e-10)),95)),
                               "severe":int(np.count_nonzero((v>4)|(v<.25))),
                               "log_energy":float(np.sum(np.log(np.maximum(v,1e-10))**2))}
        return report

    def manifest(self):
        data = self.obj.data
        key = data.shape_keys
        lengths=np.array([p.loop_total for p in data.polygons],dtype=np.int32)
        materials=np.array([p.material_index for p in data.polygons],dtype=np.int32)
        verts=np.empty(len(data.loops),dtype=np.int32)
        data.loops.foreach_get("vertex_index",verts)
        uv_layers={}
        for layer in data.uv_layers:
            uv=np.empty(len(layer.uv)*2,dtype=np.float32)
            layer.uv.foreach_get("vector",uv)
            uv_layers[layer.name]=hash_array(uv)
        keys={}
        if key is not None:
            for block in key.key_blocks:
                if not block.name.startswith("BP7_joint_corrective_") and (self.obj.name!="cloth1" or block.name!="Basis"):
                    keys[block.name]=hash_array(vecs(block.data))
        return {"vertex_count":len(data.vertices),"rest_xyz":hash_array(vecs(data.vertices)),
                "faces": hash_array(np.concatenate((lengths, verts))),
                "material_slots":[m.name for m in data.materials],
                "material_assignments":hash_array(materials),"uv_layers":uv_layers,"original_shape_keys":keys}


def contact_depth(surface,x,part,other,y,other_part,b,t):
    """Signed sampled intrusion where triangles intersect, with no volume claim."""
    hits=b.overlap(t) if b and t else []
    if not hits:
        return set(),0.
    i=surface.parts[part]; j=other.parts[other_part]
    seen=set()
    for a,c in hits:
        ii,jj=int(i[a]),int(j[c])
        if surface is other:
            if ii==jj or np.intersect1d(surface.seam[ii],other.seam[jj]).size:
                continue
            if part==other_part and ii>jj:
                ii,jj=jj,ii
        seen.add((ii,jj))
    deepest=0.
    for loc,src,ids,target_bvh in ((x,surface,{i for i,j in seen},t),(y,other,{j for i,j in seen},b)):
        for face in ids:
            vertices=loc[src.t[face]]
            for point in np.vstack([vertices,vertices.mean(axis=0)]):
                nearest,normal,_,d=target_bvh.find_nearest(Vector(point),.035)
                if nearest is not None and (Vector(point)-nearest).dot(normal) < -1e-6:
                    deepest=max(deepest,d)
    return seen,deepest*1000


def collisions_mesh(surfaces, coords):
    body=surfaces["body"]
    trees={}
    requests=[("body_self","body","arm_L","body","arm_R"),
              ("body_self","body","arm_L","body","torso"),
              ("body_self","body","arm_R","body","torso"),
              ("body_self","body","arm_L","body","arm_L"),
              ("body_self","body","arm_R","body","arm_R")]
    for garment in ("cloth1","metal"):
        requests.extend(("body_clothing","body",part,garment,"all") for part in ("arm_L","arm_R"))
        requests.extend(("body_clothing",garment,part,"body","torso") for part in ("arm_L","arm_R"))
    requests.extend(("body_hair","body",part,"hair","all") for part in ("arm_L","arm_R"))
    stats={}
    for tag,a,p,b,q in requests:
        for n,k in ((a,p),(b,q)):
            if (n,k) not in trees:
                s=surfaces[n]
                trees[n,k]=bvh(coords[n],s.t[s.parts[k]])
        pairs,depth=contact_depth(surfaces[a],coords[a],p,surfaces[b],coords[b],q,trees[a,p],trees[b,q])
        stats[(tag,a,p,b,q)]=(pairs,depth)
    return stats


def palm_at(surface,ids,xyz):
    patches={}
    for side in SIDE:
        mask=np.isin(surface.t,ids[side])
        tri=surface.t[np.sum(mask,axis=1)>=2]
        if not len(tri):
            return {}
        vertices=xyz[tri]
        cross=np.cross(vertices[:,1]-vertices[:,0],vertices[:,2]-vertices[:,0])
        area=np.linalg.norm(cross,axis=1)/2
        n=cross.sum(axis=0)
        n=n/max(1e-9,np.linalg.norm(n))
        patches[side]=(tri,vertices,area,n,bvh(xyz,tri))
    report={}
    for side,other in (("L","R"),("R","L")):
        _,v,a,n,_=patches[side]
        tree=patches[other][4]
        points=v.mean(axis=1)
        hits=[tree.find_nearest(Vector(p)) for p in points]
        distance=np.array([h[3] for h in hits])
        opposing=np.array([h[1].dot(Vector(n))<-.66 for h in hits])
        report[side]={"minimum_mm":1000*float(distance.min()),"median_mm":1000*float(np.median(distance)),
                      "area_coverage_within_3mm_and_opposed":float(a[(distance<=.003)&opposing].sum()/a.sum()),
                      "pad_area_cm2":float(a.sum()*10000),
                      "normal":n.tolist()}
    report["opposition_degrees"]=math.degrees(math.acos(float(np.clip(-patches["L"][3]@patches["R"][3],-1,1))))
    return report


def pose():
    result={}
    for side in SIDE:
        s={}
        for kind in ("shoulder","arm_Upper","arm_Lower","hand"):
            p=bone(kind,side)
            s[kind]={"head":list(p.head), "tail":list(p.tail), "q":list(p.matrix.to_quaternion().normalized())}
        s["elbow_bend_deg"]=math.degrees((bone("arm_Upper",side).tail-bone("arm_Upper",side).head)
                                        .angle(bone("arm_Lower",side).tail-bone("arm_Lower",side).head))
        s["wrist_bend_deg"]=math.degrees((bone("arm_Lower",side).tail-bone("arm_Lower",side).head)
                                        .angle(bone("hand",side).tail-bone("hand",side).head))
        result[side]=s
    return result


def render():
    folder=OUT/"renders"/LABEL
    folder.mkdir(exist_ok=True,parents=True)
    d=bpy.data.cameras.new("BP7 audit camera")
    camera=bpy.data.objects.new("BP7 audit camera",d)
    SC.collection.objects.link(camera)
    SC.camera=camera
    d.type="ORTHO"
    d.ortho_scale=1.46
    SC.render.engine="BLENDER_WORKBENCH"
    SC.render.resolution_x=1000
    SC.render.resolution_y=910
    SC.render.resolution_percentage=100
    SC.render.image_settings.file_format="PNG"
    SC.render.film_transparent=False
    sh=SC.display.shading
    sh.light="STUDIO"
    sh.color_type="MATERIAL"
    sh.show_shadows=True
    sh.show_cavity=True
    sh.cavity_type="BOTH"
    center=Vector((0,-.018,1.483))
    direction={"front":(0,-1,0),"side":(1,0,0),"three_quarter":(.64,-1,.07)}
    for f in RENDERS:
        at(f)
        views = ("front","side","three_quarter") if f in {37,73,85,157,217,229,253,265,283,301} else ("front",)
        for v in views:
            camera.location=center+4*Vector(direction[v]).normalized()
            camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
            SC.render.filepath=str(folder/f"{f:03d}_{v}.png")
            bpy.ops.render.render(write_still=True)


def main():
    geometry_only = "render-only" in sys.argv[sys.argv.index("--")+1:]
    keyframes_only = "keyframes-only" in sys.argv[sys.argv.index("--")+1:]
    if geometry_only:
        render()
        return
    at(1)
    surfaces={o.name:Surface(o) for o in SC.objects if o.type=="MESH"}
    # Freeze partition IDs from the original source so a weight change cannot
    # remove an offending triangle from the audited body or garment partition.
    partition_file=OUT/"source_partitions.json"
    if LABEL==SOURCE:
        partition_file.write_text(json.dumps({n:{k:v.tolist() for k,v in s.parts.items()} for n,s in surfaces.items()}))
    else:
        reference=json.loads(partition_file.read_text())
        for n,s in surfaces.items():
            s.parts={k:np.asarray(v,dtype=int) for k,v in reference[n].items()}
    coords={n:evaluate(s.obj) for n,s in surfaces.items()}
    np.savez_compressed(OUT/f"neutral_{LABEL}.npz",**coords)
    neutral_raw=collisions_mesh(surfaces,coords)
    ref_file=OUT/"source_collision_ids.json"
    if LABEL==SOURCE:
        ref_file.write_text(json.dumps({"|".join(k):sorted(v[0]) for k,v in neutral_raw.items()}))
    ref_pairs={tuple(k.split("|")):set(map(tuple,v)) for k,v in json.loads(ref_file.read_text()).items()}
    vrm=RIG.data.vrm_addon_extension
    mapping=vrm.vrm1.humanoid.human_bones.human_bone_name_to_human_bone() if vrm.spec_version.startswith("1") else {}
    manifest={"rig_bones":[(b.name,b.parent.name if b.parent else None,b.use_deform,[list(r) for r in b.matrix_local]) for b in RIG.data.bones],
              "vrm_version":str(vrm.spec_version),"vrm_mapping":{getattr(k,"value",str(k)):v.node.bone_name for k,v in mapping.items()},
              "surfaces":{n:s.manifest() for n,s in surfaces.items()},
              "images":{i.name:{"source":i.source, "dimensions":list(i.size),
                                 "packed_hashes":[hashlib.sha256(f.packed_file.data).hexdigest() for f in i.packed_files]}
                        for i in bpy.data.images if i.type!="RENDER_RESULT"}}
    if LABEL!="source":
        old=json.loads((OUT/"manifest_source.json").read_text())
        comparable=json.loads(json.dumps(manifest))
        manifest["source_equivalence"]={key:value==comparable[key] for key,value in old.items()}
    (OUT/f"manifest_{LABEL}.json").write_text(json.dumps(manifest,indent=2))
    model_source=json.loads((OUT/f"build_{'r1' if LABEL=='source' else LABEL}.json").read_text())
    ids=model_source["clap"]["pad_vertices"]
    rows=[]
    previous=None
    for f in (RENDERS if keyframes_only else range(1,338)):
        at(f)
        x={n:evaluate(s.obj) for n,s in surfaces.items()}
        stats=collisions_mesh(surfaces,x)
        collisions={}
        hand_hand=0
        for k,(pairs,depth) in stats.items():
            tag,a,p,b,q=k
            if k==("body_self","body","arm_L","body","arm_R"):
                hand_hand=len(pairs)
            r=collisions.setdefault(tag,{"pairs_raw":0,"pairs_above_neutral":0,"peak_signed_depth_proxy_mm":0,"parts":{}})
            n=len(pairs-ref_pairs[k])
            r["pairs_raw"]+=len(pairs)
            r["pairs_above_neutral"]+=n
            r["peak_signed_depth_proxy_mm"]=max(r["peak_signed_depth_proxy_mm"],depth)
            if pairs:
                r["parts"]["/".join(k[1:])]={"raw":len(pairs),"added":n,"depth_mm":depth}
        r={"frame":f,"edge":{n:s.edges_at(x[n]) for n,s in surfaces.items() if n in ("body","cloth1")},
           "collisions":collisions,"left_right_arm_pairs":hand_hand,"pose":pose()}
        if f in range(217,266):
            r["palms"]=palm_at(surfaces["body"],ids,x["body"])
        if previous:
            r["step_deg"]={side:{kind:quat_delta(previous[side][kind]["q"],r["pose"][side][kind]["q"]) for kind in ("arm_Upper","arm_Lower","hand")} for side in SIDE}
        previous=r["pose"]
        rows.append(r)
        if f in (1,37,73,145,229,283,337):
            print("BP7_AUDIT",LABEL,f,"collision classes",[(k,v["pairs_raw"]) for k,v in collisions.items()],flush=True)
        if f==337:
            np.savez_compressed(OUT/f"end_{LABEL}.npz",**x)
    report={"file":str(FILE),"sha256":hashlib.sha256(FILE.read_bytes()).hexdigest(),
            "timeline":[SC.frame_start,SC.frame_end],"frames_checked":len(rows),
            "depth_method":"Maximum sampled nearest-normal behind-surface distance for vertices and centroids of intersecting face pairs, clipped to 35 mm. Partition normals are not a closed-volume ground truth.",
            "coverage_method":"Area-weighted pad triangle centroid proximity to partner pad within 3 mm with opposing surface normals. Not a pressure simulation.",
            "scope":"Raw and neutral-adjusted upper-arm/body/body, body/garment, body/hair BVH triangle intersections at evaluated frame times. Shoulder blending seam gaps and between-frame collisions are not exhaustively certified.",
            "rows":rows}
    (OUT/f"audit_{LABEL}{'_keyframes' if keyframes_only else ''}.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    if "no-render" not in sys.argv[sys.argv.index("--")+1:]:
        render()
    print("BP7_VALIDATED",LABEL,len(rows),flush=True)


if __name__=="__main__":
    main()

