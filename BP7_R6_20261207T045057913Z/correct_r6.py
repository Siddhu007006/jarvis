"""Close the posed R5 armhole boundary using sparse skin-only corrective keys."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

ARGS=sys.argv[sys.argv.index("--")+1:]
OUT=Path(ARGS[0]).resolve()
TRIAL=ARGS[1] if len(ARGS)>1 else "rim_only"
BASELINE=Path(bpy.data.filepath).resolve()
R5_SHA256="1ffe62baa9a467427ea2273c6fe6fbb654d79eb07173e80cb3be5aff43008b35"
RIG=bpy.data.objects["Armature"]
BODY=bpy.data.objects["body"]
CLOTH=bpy.data.objects["cloth1"]
SC=bpy.context.scene
# Coincident bind-space boundary pairs traced through rendered crease pixels.
# The terminal pair on each side stays as an unmodified anchor.
RIMS={"L":((4213,41),(4356,137),(4223,81),(4355,136)),
      "R":((4436,245),(4566,340),(4446,283),(4565,339))}
INNER_SUPPORT={"L":(4341,4148),"R":(4551,4379)}
CHECK_FRAMES=(1,19,28,37,46,55,73,85,97,109,127,145,157,181,199,217,229,241,253,265,274,283,301,319,337)
TARGET_TOLERANCE_M=.00012


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def readco(seq):
    out=np.empty(len(seq)*3,dtype=np.float32)
    seq.foreach_get("co",out)
    return out.reshape(-1,3)


def at(frame):
    SC.frame_set(frame)
    bpy.context.view_layer.update()


def smooth(a,b,x):
    t=float(np.clip((x-a)/(b-a),0,1))
    return t*t*(3-2*t)


def positions(obj):
    e=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if len(e.data.vertices)!=len(obj.data.vertices):
        raise ValueError("Unexpected evaluated topology change")
    m=np.array(e.matrix_world)
    return readco(e.data.vertices)@m[:3,:3].T+m[:3,3]


def weights(ids):
    result={}
    for i in ids:
        usable=[]
        for group in BODY.data.vertices[i].groups:
            name=BODY.vertex_groups[group.group].name
            if (bone:=RIG.data.bones.get(name)) and bone.use_deform:
                usable.append((name,float(group.weight)))
        total=sum(w for _,w in usable)
        result[i]=[(name,w/total) for name,w in usable]
    return result


def skin_linear(groups):
    blend=np.zeros((3,3))
    for name,w in groups:
        b=RIG.pose.bones[name]
        transform=b.matrix@b.bone.matrix_local.inverted()
        blend+=w*np.asarray(transform.to_3x3())
    return blend


def assert_source():
    if digest(BASELINE)!=R5_SHA256 or not OUT.is_dir():
        raise ValueError("Unexpected R5 identity or missing new output directory")
    if RIG.matrix_world!=BODY.matrix_world or BODY.matrix_world!=CLOTH.matrix_world:
        raise ValueError("Mesh and rig coordinates must agree for this traced patch")
    if SC.frame_start!=1 or SC.frame_end!=337:
        raise ValueError("Unexpected timeline")
    arc=next(m for m in BODY.modifiers if m.type=="ARMATURE")
    if arc.use_deform_preserve_volume or arc.object!=RIG or arc.use_bone_envelopes:
        raise ValueError("Need R5's linear, vertex-group-only armature")
    a,b=readco(BODY.data.vertices),readco(CLOTH.data.vertices)
    for pairs in RIMS.values():
        if any(np.linalg.norm(a[i]-b[j])>.000015 for i,j in pairs):
            raise ValueError("Armhole correspondence no longer matches R5")


def calculate():
    mutable={s:[i for i,_ in pairs[:-1]] for s,pairs in RIMS.items()}
    if TRIAL=="rim_with_inner_support":
        for side,ids in INNER_SUPPORT.items():
            mutable[side].extend(ids)
    group_map=weights([i for col in mutable.values() for i in col])
    deltas={s:[] for s in RIMS}
    evidence=[]
    linear= np.asarray(BODY.matrix_world.to_3x3())
    for f in range(1,338):
        at(f)
        body=positions(BODY)
        cloth=positions(CLOTH)
        data={"frame":f,"sides":{}}
        for side,pairs in RIMS.items():
            humerus=RIG.pose.bones[f"arm_Upper_{side}"]
            elevation=(humerus.tail-humerus.head).normalized().z
            gap=np.stack([cloth[j]-body[i] for i,j in pairs])
            # Fade out near resting poses and when the measured seam is already
            # closed. Preserve contact poses and the original T-pose exactly.
            visible_opening=max(0.,-gap[2,2])
            factor=smooth(-.40,-.045,elevation)*smooth(.0012,.004,visible_opening)
            if f in (1,337):
                factor=0.
            change=[]
            targets=[v.copy() for v in gap[:-1]]
            if TRIAL=="rim_with_inner_support":
                # The rim-only trial removed the split but left a brighter
                # diagonal in the immediately adjacent triangle. Follow the
                # rim along the longitudinal direction for two interior
                # vertices, leaving anterior depth and deltoid outline fixed.
                targets.append(np.array((0.,0.,.16*gap[2,2]+.12*gap[1,2])))
                targets.append(np.array((0.,0.,.29*gap[2,2])))
            for i,wanted in zip(mutable[side],targets):
                linear_skin=linear@skin_linear(group_map[i])
                change.append(np.linalg.solve(linear_skin,wanted*factor))
            deltas[side].append(np.array(change).ravel())
            if f in CHECK_FRAMES:
                data["sides"][side]={"elevation":float(elevation),"activation":factor,
                                     "rim_gaps_mm":(gap*1000).tolist()}
        if data["sides"]:
            evidence.append(data)
    return mutable,{s:np.asarray(series) for s,series in deltas.items()},evidence


def pack_modes(series):
    """Use the fewest sparse corrective shapes meeting the subpixel fit target."""
    u,s,v=np.linalg.svd(series,full_matrices=False)
    for k in range(1,len(s)+1):
        error=float(np.max(np.linalg.norm((series-(u[:,:k]*s[:k])@v[:k]).reshape(337,-1,3),axis=2)))
        if error<=TARGET_TOLERANCE_M:
            return u[:,:k]*s[:k],v[:k],error
    raise ValueError("Unable to pack armhole correctives")


def add_keys(mutable,delta):
    shape=BODY.data.shape_keys
    basis=readco(shape.reference_key.data)
    at(1)
    made={}
    for side,ids in mutable.items():
        coeff,axes,error=pack_modes(delta[side])
        rows=[]
        for i,direction in enumerate(axes):
            name=f"BP7_R6_Armhole_{side}_{i+1}"
            amplitude=float(np.max(np.abs(coeff[:,i])))
            key=BODY.shape_key_add(name=name,from_mix=False)
            key.slider_min=-1.
            key.slider_max=1.
            data=basis.copy()
            data[ids]+=direction.reshape(-1,3)*amplitude
            key.data.foreach_set("co",data.ravel())
            for frame,val in enumerate(coeff[:,i]/amplitude,start=1):
                key.value=0. if abs(val)<1e-10 else float(val)
                key.keyframe_insert(data_path="value",frame=frame,group="BP7 R6 Armhole")
            rows.append({"name":name,"max_component_m":amplitude})
        made[side]={"keys":rows,"max_fit_error_mm":error*1000}
    for bag in shape.animation_data.action.layers[0].strips[0].channelbags:
        for curve in bag.fcurves:
            if curve.data_path.startswith('key_blocks["BP7_R6_Armhole_'):
                for point in curve.keyframe_points:
                    point.interpolation="LINEAR"
    return made


def main():
    if TRIAL not in {"rim_only","rim_with_inner_support"}:
        raise ValueError("Unknown local armhole mode")
    assert_source()
    dest=OUT/"BlackPrince_BP7_r6.blend"
    if dest.exists():
        raise FileExistsError(dest)
    ids,delta,evidence=calculate()
    morphs=add_keys(ids,delta)
    at(1)
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(dest),compress=True)
    report={"variant":TRIAL,"r5_path":str(BASELINE),"r5_sha256":digest(BASELINE),
            "r6_sha256":digest(dest),"rim_pairs":RIMS,"allowed_body_vertex_ids":ids,
            "shape_keys":morphs,"source_pose_findings":evidence}
    (OUT/"build.json").write_text(json.dumps(report,indent=2))
    print("R6_SAVED",dest,ids,morphs,flush=True)


if __name__=="__main__":
    main()

