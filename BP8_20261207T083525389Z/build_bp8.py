"""Create a master and eight range-limited Blender qualification previews from R6."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Quaternion, Vector

OUT=Path(sys.argv[sys.argv.index("--")+1]).resolve()
SOURCE=Path(bpy.data.filepath).resolve()
sys.dont_write_bytecode=True
sys.path.insert(0,str(OUT))
from black_prince_movement_lab.catalog import CATEGORIES, spec
from black_prince_movement_lab.motion import LIMITS, SIDES, get_motion, smooth

EXP="b48d5f70ec7b104b68714362a8e60eb70723d8619972c858a51c57f1ac9134a4"
DEFAULTS={k:v[2] for k,v in LIMITS.items()}
BODIES=("body","cloth1","emote","hair","metal")
MASTER="BlackPrince_BP8_Master.blend"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key_actions(motion):
    return motion.rig.animation_data, motion.body.data.shape_keys.animation_data


def camera(scene,name,target,delta,scale):
    data=bpy.data.cameras.new(name)
    ob=bpy.data.objects.new(name,data)
    scene.collection.objects.link(ob)
    data.type="ORTHO"
    data.ortho_scale=scale
    ob.location=Vector(target)+Vector(delta).normalized()*5
    ob.rotation_euler=(Vector(target)-ob.location).to_track_quat("-Z","Y").to_euler()
    ob.hide_set(True)
    return ob


def blend_profile(a,b,t):
    return {s:{k:a.get(s,{}).get(k,default)*(1-t)+b.get(s,{}).get(k,default)*t
               for k,default in DEFAULTS.items()}|{"distributed":a.get(s,{}).get("distributed",False) or
                                                                 b.get(s,{}).get("distributed",False)}
            for s in SIDES}


def capture(motion):
    return ({n:tuple(b.rotation_quaternion) for n,b in motion.bones.items()},
            {k.name:float(k.value) for k in motion.original_morphs})


def blend_raw(a,b,t):
    return ({n:Quaternion(a[0][n]).slerp(Quaternion(b[0][n]),t) for n in a[0]},
            {n:(1-t)*a[1][n]+t*b[1][n] for n in a[1]})


def schedule(case):
    if case["reference"]:
        first,last=case["reference"]
        return 8+(last-first+1)+8+1, 8+max(0,last-first-2)
    n=len(case["waypoints"])
    return 14+(n-1)*8+7+10+1,14+(n-1)*8


def move(motion,case,step,duration,approved,normal):
    if case["reference"]:
        first,last=case["reference"]
        if step<8:
            motion.raw(*blend_raw(normal,approved[first],smooth(step/8)))
            return
        index=step-8+first
        if index<=last:
            motion.raw(*approved[index])
            return
        motion.raw(*blend_raw(approved[last],normal,smooth((step-8-last+first)/8)))
        return
    goals=case["waypoints"]
    if step<=14:
        p=blend_profile({},goals[0],smooth(step/14))
    elif step<14+8*(len(goals)-1):
        k=(step-14)//8
        p=blend_profile(goals[k],goals[k+1],smooth(((step-14)%8)/8))
    else:
        last=14+8*(len(goals)-1)+7
        p=blend_profile(goals[-1],{},smooth((step-last)/(duration-1-last)))
    motion.apply(p)


def new_action(owner,name):
    action=bpy.data.actions.new(name=name)
    action.use_fake_user=True
    animation=owner.animation_data_create()
    animation.action=action
    animation.action_slot=action.slots.new(id_type=owner.id_type,name=owner.name)
    return action


def curve(action,owner,path,index,frames,values,group):
    values=np.asarray(values,dtype=np.float32)
    if np.max(np.abs(values-values[0]))<1e-7:
        ids=[0,len(frames)-1]
    else:
        changes=np.flatnonzero(np.abs(np.diff(values))>1e-7)
        ids=np.unique(np.r_[0,changes,changes+1,len(frames)-1])
    fc=action.fcurve_ensure_for_datablock(owner,path,index=index,group_name=group)
    fc.keyframe_points.clear()
    fc.keyframe_points.add(len(ids))
    fc.keyframe_points.foreach_set("co",np.column_stack((frames[ids],values[ids])).astype(np.float32).ravel())
    interpolation=fc.keyframe_points[0].bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    fc.keyframe_points.foreach_set("interpolation",np.full(len(ids),interpolation,dtype=np.int32))
    fc.update()


def new_fixture(scene):
    room=bpy.data.collections.new("BP8 diagnostic geometry")
    scene.collection.children.link(room)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16,ring_count=8,radius=1)
    ball=bpy.context.object
    bpy.ops.mesh.primitive_cylinder_add(vertices=20,radius=1,depth=2)
    rod=bpy.context.object
    bpy.ops.mesh.primitive_cube_add(size=2)
    board=bpy.context.object
    objects={}
    for obj,label in ((ball,"Spherical grip"),(rod,"Cylindrical or power grip"),(board,"Typing key plane")):
        obj.name="BP8 "+label
        room.objects.link(obj)
        for other in list(obj.users_collection):
            if other!=room:
                other.objects.unlink(obj)
        obj.color=(.16,.44,.68,1)
        obj.hide_render=True
        obj.hide_viewport=True
        objects[label]=obj
    return objects


def fixture_for(case,motion):
    kind={"Spherical grip":"Spherical grip","Cylindrical grip":"Cylindrical or power grip",
          "Power grip":"Cylindrical or power grip","Keyboard typing":"Typing key plane"}.get(case["title"])
    if not kind:
        return None
    side=case["side"]
    hand=motion.bones[f"hand_{side}"]
    direction=(hand.tail-hand.head).normalized()
    if kind=="Typing key plane":
        tips=[motion.bones[f"{d}3_{side}"].tail for d in ("index","middle","ring","little")]
        center=sum(tips,Vector((0,0,0)))/4
        center.z=min(v.z for v in tips)-.011
        return {"kind":kind,"center":list(center),"size":[.052,.040,.005],"axis":[0,0,1]}
    palm=hand.head.lerp(hand.tail,.8)
    inward=hand.matrix.to_quaternion()@Vector((0,0,-1))
    center=palm+direction*.021+inward*.021
    return {"kind":kind,"center":list(center),"size":[.027,.027,.027] if kind=="Spherical grip" else [.019,.019,.063],
            "axis":list(direction.cross(inward).normalized())}


def animate_fixture(objects,cases):
    total=cases[-1]["end"]
    for kind,obj in objects.items():
        for f in (1,total):
            obj.hide_render=True
            obj.hide_viewport=True
            obj.keyframe_insert("hide_render",frame=f)
            obj.keyframe_insert("hide_viewport",frame=f)
        for c in cases:
            goal=c.get("fixture")
            if not goal or goal["kind"]!=kind:
                continue
            obj.location=goal["center"]
            obj.scale=goal["size"]
            obj.rotation_euler=Vector(goal["axis"]).to_track_quat("Z","Y").to_euler()
            for f,enabled in ((c["start"]-1,False),(c["start"],True),(c["end"]-1,True),(c["end"],False)):
                obj.hide_render=not enabled
                obj.hide_viewport=not enabled
                for prop in ("hide_render","hide_viewport","location","scale","rotation_euler"):
                    obj.keyframe_insert(prop,frame=f)
        for layer in obj.animation_data.action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for fc in bag.fcurves:
                        for p in fc.keyframe_points:
                            p.interpolation="CONSTANT"


def setup_views(scene):
    shapes={
        "Front":((0,0,1.33),(0,-1,0),1.63),
        "Side":((0,0,1.33),(1,0,0),1.63),
        "Rear":((0,0,1.33),(0,1,0),1.63),
        "Three-quarter":((0,0,1.33),(0.7,-1,0.15),1.55),
        "Left hand":((.38,-.25,1.36),(.56,-1,.2),.31),
        "Right hand":((-.38,-.25,1.36),(-.56,-1,.2),.31),
    }
    for name,(target,delta,scale) in shapes.items():
        ob=camera(scene,"BP8 "+name,target,delta,scale)
        if name=="Three-quarter":
            scene.camera=ob
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=="VIEW_3D":
                sp=area.spaces.active
                sp.show_region_ui=True
                sp.overlay.show_overlays=False
                sp.shading.type="SOLID"
                sp.region_3d.view_location=(0,0,1.26)
                sp.region_3d.view_distance=1.92
                sp.region_3d.view_rotation=scene.camera.rotation_euler.to_quaternion()
                sp.region_3d.view_perspective="ORTHO"


def main():
    if digest(SOURCE)!=EXP:
        raise ValueError("The approved R6 file changed")
    scene=bpy.context.scene
    motion=get_motion()
    previous=key_actions(motion)
    for a in previous:
        a.action.use_fake_user=True
    approval=(previous[0].action.name,previous[1].action.name)
    approved={}
    for f in range(1,338):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        approved[f]=capture(motion)
    scene.frame_set(1)
    for a in previous:
        a.action=None
    motion.apply({})
    normal=capture(motion)
    fixtures=new_fixture(scene)

    sections=[key for key,_ in CATEGORIES]
    cases=sorted(spec(),key=lambda case:sections.index(case["category"]))
    timeline=1
    profiles=[]
    mutable=list(motion.bones)
    shape_names=[k.name for k in motion.original_morphs]
    records=[]
    prior=None
    for item in cases:
        duration,goal=schedule(item)
        start=timeline
        item.update(start=start,end=start+duration-1,peak=start+goal)
        for n in range(duration):
            move(motion,item,n,duration,approved,normal)
            pose,shape=capture(motion)
            rot=np.array([pose[k] for k in mutable],dtype=np.float32)
            if prior is not None:
                rot[np.sum(rot*prior,axis=1)<0]*=-1
            prior=rot.copy()
            profiles.append(rot)
            records.append([shape[k] for k in shape_names])
            if n==goal:
                item["fixture"]=fixture_for(item,motion)
            timeline+=1
        if timeline%100==0 or len(profiles)==duration:
            print("BP8_BAKE",timeline,item["id"],flush=True)

    rotations=np.stack(profiles)
    shape_values=np.asarray(records)
    frames=np.arange(1,timeline)
    rig=motion.rig
    shape=motion.body.data.shape_keys
    act=new_action(rig,"BP8 Master Upper-Limb Motion")
    sk=new_action(shape,"BP8 Master Pose Correctives")
    for i,name in enumerate(mutable):
        for j in range(4):
            curve(act,rig,motion.bones[name].path_from_id("rotation_quaternion"),j,frames,rotations[:,i,j],name)
    for i,name in enumerate(shape_names):
        curve(sk,shape,shape.key_blocks[name].path_from_id("value"),0,frames,shape_values[:,i],"BP8 armhole diagnostics")
    animate_fixture(fixtures,cases)

    scene.timeline_markers.clear()
    for case in cases:
        scene.timeline_markers.new(f"{case['side']} {case['title']}",frame=case["start"])
    scene["bp8_diagnostic"]=True
    scene["bp8_suite_root"]=str(OUT)
    scene["bp8_master_action"]=act.name
    scene["bp8_shape_action"]=sk.name
    scene["bp8_approval_actions"]=list(approval)
    scene.render.fps=24
    setup_views(scene)
    bpy.ops.object.select_all(action="DESELECT")
    rig.select_set(True)
    bpy.context.view_layer.objects.active=rig
    manifest={"source_path":str(SOURCE),"source_sha256":EXP,"master":MASTER,"source_actions":list(approval),
               "fps":24,"frames":timeline-1,"catalog":cases,"sections":[],"stress_seed":8072026}
    for cat,label in CATEGORIES:
        subset=[c for c in cases if c["category"]==cat]
        assert sum(c["end"]-c["start"]+1 for c in subset)==subset[-1]["end"]-subset[0]["start"]+1
        name=f"BP8_{len(manifest['sections'])+1:02d}_{cat}.blend"
        manifest["sections"].append({"id":cat,"label":label,"start":subset[0]["start"],"end":subset[-1]["end"],"file":name})
    def save(filename,start,end,initial):
        path=OUT/filename
        if path.exists():
            raise FileExistsError(path)
        scene.frame_start=start
        scene.frame_end=end
        scene.frame_set(initial)
        bpy.context.preferences.filepaths.save_version=0
        bpy.ops.wm.save_as_mainfile(filepath=str(path),compress=True,copy=True)
    save(MASTER,1,timeline-1,1)
    for sec in manifest["sections"]:
        save(sec["file"],sec["start"],sec["end"],sec["start"])
    np.savez_compressed(OUT/"baked_channels.npz",bone_names=np.array(mutable),key_names=np.array(shape_names),
                        quaternions=rotations,weights=shape_values)
    (OUT/"clips.json").write_text(json.dumps(manifest,indent=2))
    print("BP8_BUILT",len(cases),timeline-1,flush=True)


if __name__=="__main__":
    main()

