"""Evaluate both hand charts and fixed-object grasp candidates in fresh Blender."""
from pathlib import Path
from random import Random
import runpy
from statistics import median
import sys
from time import perf_counter

import bpy
from mathutils import Matrix, Quaternion, Vector
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent),str(ROOT/"verification")]
from BlackPrince.hand23.profile import HandGoal,HandMove,curl,engine as old_engine
from BlackPrince.hand23.contact import fixture as old_fixture,object_pose as old_wrap,preshape
from BlackPrince.hand23.surface import PalmCorrective,mirror
from BlackPrince.hand23r1.arch import engine
from BlackPrince.hand23r1.grasp import Anchored,ObjectGoal,feedback,supported_plan
from BlackPrince.hand23r1.mesh import MeshProbe
from BlackPrince.hand23r1.surface import Corrective
from BlackPrince.ues.anatomy import load_anatomy,multiply,rotate
from BlackPrince.ues.publication import atomic_json,sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.3-R1/verification"
MASTER=ROOT/"BlackPrince_Master.blend"
DETACH=runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="r1_detach")["detached"]


def prop_mesh(fixture):
    spec=fixture.shape
    loc=fixture.anchor.point(spec.center)
    if spec.kind=="sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=28,ring_count=14,radius=spec.radius,location=loc)
    elif spec.kind=="cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=36,radius=spec.radius,depth=2.*spec.half_length,location=loc)
    else:
        bpy.ops.mesh.primitive_cube_add(size=2.,location=loc)
    obj=bpy.context.view_layer.objects.active
    if spec.kind=="box":
        obj.scale=(spec.radius,spec.half_length,spec.radius)
    orientation=multiply(fixture.anchor.orientation_xyzw,spec.orientation)
    if spec.kind=="cylinder":
        x,y,z,w=orientation
        rot=Quaternion((w,x,y,z)) @ Quaternion((1.,0.,0.),-np.pi/2.)
    else:
        x,y,z,w=orientation
        rot=Quaternion((w,x,y,z))
    obj.rotation_mode="QUATERNION"
    obj.rotation_quaternion=rot
    obj.color=(.14,.57,.72,1.)
    wire=obj.modifiers.new("See contact surfaces","WIREFRAME")
    wire.thickness=.00065
    return obj


def render(context,skin,frame,wrist,label,fixture=None,*,mode="dressed"):
    stage=context.scene
    states={obj:obj.hide_render for obj in stage.objects if obj.type=="MESH"}
    for obj in states:
        if mode=="skin":
            obj.hide_render=obj!=skin
    marker=prop_mesh(fixture) if fixture else None
    stage.render.engine="BLENDER_WORKBENCH"
    shade=stage.display.shading
    shade.color_type="OBJECT"
    shade.light="STUDIO"
    shade.show_cavity=True
    shade.cavity_type="BOTH"
    skin.color=(.82,.58,.46,1.)
    stage.render.resolution_x=420
    stage.render.resolution_y=340
    stage.render.resolution_percentage=100
    stage.render.image_settings.file_format="PNG"
    camera=stage.camera
    if camera is None or camera.name!="R1 proof camera":
        camera=bpy.data.objects.new("R1 proof camera",bpy.data.cameras.new("R1 proof camera"))
        stage.collection.objects.link(camera)
        stage.camera=camera
    camera.data.type="ORTHO"
    camera.data.ortho_scale=.238
    center=Vector(wrist.point(tuple(x*.079 for x in frame.axis)))
    if fixture:
        center=center.lerp(Vector(fixture.anchor.point(fixture.shape.center)),.32)
    directions={"palm":tuple(a-.18*b for a,b in zip(frame.palmar,frame.axis)),
                "radial":tuple(a+.15*b for a,b in zip(frame.radial,frame.palmar)),
                "three-quarter":tuple(a*.71+b*.62-c*.31 for a,b,c in zip(frame.radial,frame.palmar,frame.axis))}
    for name,vector in directions.items():
        camera.location=center+Vector(rotate(wrist.orientation_xyzw,vector)).normalized()
        camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
        stage.render.filepath=str(OUT/"renders"/f"{label}-{mode}-{name}.png")
        bpy.ops.render.render(write_still=True)
    if marker:
        data=marker.data
        bpy.data.objects.remove(marker,do_unlink=True)
        bpy.data.meshes.remove(data)
    for obj,value in states.items():
        obj.hide_render=value


def step(ctx,rig,motor,shape,request,*,watch=None,times=None):
    result=motor.submit("verify",request.compile(motor))
    assert result.status=="accepted",result
    while motor.active:
        start=perf_counter()
        result=motor.tick(1/30)
        mirror(rig,motor)
        shape.update(ctx,motor)
        if times is not None:
            times.append((perf_counter()-start)*1000)
        if watch:
            watch(motor)
    assert result.status=="reached",result


def chart_metric(frame,goal):
    values=[]
    for d in ("index","middle","ring","little"):
        q=np.asarray(frame.local(d,goal)[0].position_m)
        before=np.asarray(frame.local(d,HandGoal())[0].position_m)
        values.append({"digit":d,"radial_m":float(q@frame.radial),"palmar_m":float(q@frame.palmar),
                       "palmar_offset_m":float((q-before)@frame.palmar)})
    return values


def main():
    (OUT/"renders").mkdir(parents=True,exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(MASTER),use_scripts=False)
    base=load_anatomy()
    master=sha(MASTER)
    assert base.source_sha256==master
    ctx=bpy.context
    rig=DETACH(ctx.scene)
    skin=bpy.data.objects["body"]
    for x in ctx.scene.objects:
        if x.type=="MESH" and x.data.shape_keys:
            for k in tuple(x.data.shape_keys.key_blocks)[1:]:
                k.value=0.
    ctx.view_layer.update()
    bind=coordinates(skin)
    body_model=engine(base).kinematics.anatomy
    probes={s:MeshProbe(skin,f,bind) for s,f in body_model.hands.items()}
    timing=[]
    arch=[]
    default={"owner_endpoint":(17.,3.),"stress":(23.,15.)}
    for version,make,shape_type in (("legacy",old_engine,PalmCorrective),("r1",engine,Corrective)):
        m=make(base)
        h=m.kinematics.anatomy
        shape=shape_type(skin,rig,h)
        for label,palm in default.items():
            target=HandGoal(palm=palm)
            step(ctx,rig,m,shape,HandMove(target,target,speed=.50))
            skin_coords=coordinates(skin)
            for s,frame in h.hands.items():
                wrist=m.state.pose.transforms[frame.wrist]
                arch.append({"version":version,"pose":label,"side":s,
                             "mcp_row":chart_metric(frame,target),"mesh":probes[s].palm(skin_coords,wrist),
                             "digit_overlap":probes[s].collision_pairs(skin_coords),"same_pose":None})
                if s=="left":
                    render(ctx,skin,frame,wrist,f"{label}-{version}",mode="skin")
            if version=="r1" and label=="stress":
                shape.shape.mute=True
                shape.update(ctx,m)
                raw=coordinates(skin)
                for item in arch[-2:]:
                    side=item["side"]
                    f=h.hands[side]
                    wrist=m.state.pose.transforms[f.wrist]
                    item["same_pose"]={"uncorrected":probes[side].palm(raw,wrist),
                          "all_mesh_delta_peak_m":float(np.linalg.norm(skin_coords-raw,axis=1).max())}
                render(ctx,skin,h.hands["left"],m.state.pose.transforms[h.hands["left"].wrist],
                       "stress-r1-shape-off",mode="skin")
                shape.shape.mute=False
                shape.update(ctx,m)
        m.reset("verify")
        mirror(rig,m)
        shape.update(ctx,m)
        assert np.array_equal(coordinates(skin),bind)
        shape.close()
    m=engine(base)
    model=m.kinematics.anatomy
    shape=Corrective(skin,rig,model)
    tests=(("owner-cylinder",ObjectGoal("cylinder",.023,.048)),
           ("tilted-small-cylinder",ObjectGoal("cylinder",.017,.037,20.,.001)),
           ("wide-cylinder",ObjectGoal("cylinder",.030,.050,-13.,.003)),
           ("sphere",ObjectGoal("sphere",.025,.039,16.,.001)),
           ("tilted-box",ObjectGoal("box",.021,.041,-16.,-.002)),
           ("short-box",ObjectGoal("box",.017,.028,29.,.004)))
    results=[]
    errors=0.
    frames=0
    # Exercise per-side fixed fixture, approach sweep and closure independently.
    for name,spec in tests:
        for side,frame in model.hands.items():
            m.reset("verify")
            mirror(rig,m)
            shape.update(ctx,m)
            plan=supported_plan(model,side,spec,skin_fit=probes[side].skin_fit)
            record={"case":name,"side":side,"object":plan.fixture.wire(),"placement":plan.placement}
            minimum={"approach":0.,"seat":0.,"closure":0.}
            phase="approach"
            def watch(active):
                nonlocal errors,frames
                frames+=1
                pose=active.state.pose.transforms[frame.wrist]
                bone=rig.pose.bones[model.segments[frame.wrist].bone]
                errors=max(errors,(bone.head-Vector(pose.position_m)).length)
                now=coordinates(skin)
                minimum[phase]=min(minimum[phase],probes[side].minimum(
                    now,plan.fixture.anchor,plan.fixture.shape))
            step(ctx,rig,m,shape,HandMove(**{side:plan.approach_hand},arm=plan.approach,speed=.50),watch=watch,times=timing)
            if plan.closure is None:
                record.update(proxy=None,mesh=None,path_min_vertex_sdf_m=minimum,disposition="UNREACHABLE")
            else:
                phase="seat"
                step(ctx,rig,m,shape,HandMove(**{side:plan.seat_hand},arm=plan.closure,speed=.50),watch=watch,times=timing)
                phase="closure"
                step(ctx,rig,m,shape,HandMove(**{side:plan.hand},speed=.50),watch=watch,times=timing)
                actual=m.state.pose.transforms[frame.wrist]
                local=plan.fixture.at(actual)
                goal=model.hand_goals(m.state)[side]
                mesh=probes[side].contact(coordinates(skin),actual,local)
                record.update(proxy=feedback(frame,goal,local),mesh=mesh,fit=plan.proxy,path_min_vertex_sdf_m=minimum,
                    disposition=mesh["status"] if min(minimum.values())>=-.001 else "PATH_INTERFERENCE")
                if name in ("owner-cylinder","sphere","tilted-box"):
                    render(ctx,skin,frame,actual,f"{side}-{name}",plan.fixture)
                if name=="owner-cylinder" and side=="left":
                    legacy=old_engine(base)
                    legacy_shape=PalmCorrective(skin,rig,legacy.kinematics.anatomy)
                    # The old candidate is compared at the same support arm,
                    # and with its original distant object seating.
                    shape.shape.value=0.
                    h0=legacy.kinematics.anatomy.hands[side]
                    obj=old_fixture(h0,"cylinder",spec.radius_m,.068)
                    g0,old_proxy=old_wrap(h0,preshape(spec.radius_m),obj)
                    step(ctx,rig,legacy,legacy_shape,HandMove(left=g0,arm=plan.closure,speed=.50))
                    old_wrist=legacy.state.pose.transforms[h0.wrist]
                    record["legacy_comparison"]={"proxy":old_proxy,
                         "mesh":probes[side].contact(coordinates(skin),old_wrist,obj)}
                    render(ctx,skin,h0,old_wrist,"left-owner-cylinder-legacy",Anchored(obj,old_wrist))
                    legacy_shape.close()
            results.append(record)
            print("UES23_R1",name,side,record["disposition"],flush=True)
    rng=Random(230101)
    for _ in range(5):
        goals=[HandGoal((rng.uniform(-20,20),rng.uniform(-8,8)),
                        (rng.uniform(3,23),rng.uniform(-5,15)),curl(rng.uniform(.16,.83),splay=rng.uniform(-7,9)))
               for i in range(2)]
        step(ctx,rig,m,shape,HandMove(*goals,speed=.50),times=timing)
    m.reset("verify")
    mirror(rig,m)
    shape.update(ctx,m)
    restored=float(np.max(abs(coordinates(skin)-bind)))
    assert restored<2e-7 and errors<2e-5
    shape.close()
    assert sha(MASTER)==master
    atomic_json(OUT/"r1.json",{"master_sha256":master,"palm":arch,"grasp":results,
              "max_wrist_error_m":errors,"bind_max_error_m":restored,"observed_grasp_samples":frames,
              "tick_samples":len(timing),"median_ms":median(timing),
              "p95_ms":float(np.percentile(timing,95)),"max_ms":max(timing),
              "five_additional_seeded_hand_combinations":True})
    print("UES23_R1_DONE",frames,len(timing),restored,flush=True)


if __name__=="__main__":
    main()
