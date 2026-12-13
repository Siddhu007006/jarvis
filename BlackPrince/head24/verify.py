"""Exercise the staged cervical pose and evaluated geometry in fresh Blender."""
from pathlib import Path
import runpy
import sys
from time import perf_counter

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.arm22.profile import ArmMove, ElbowGoal, ShoulderGoal
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24.profile import CHEST, HEAD, LIMITS, NECK, CervicalMove, engine
from BlackPrince.head24.surface import CervicalSurface
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates

OUT = ROOT/"staging/UES-2.4/verification"
VIEWS = {"front":(0.,-1.,.06),"side":(1.,0.,.06),"rear":(0.,1.,.08),"quarter":(.67,-1.,.09)}


def render(ctx, case, skin, corrected):
    scene = ctx.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "OBJECT"
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = "BOTH"
    scene.render.resolution_x, scene.render.resolution_y = 402, 416
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    if scene.camera is None or scene.camera.name != "Cervical evidence":
        camera = bpy.data.objects.new("Cervical evidence",bpy.data.cameras.new("Cervical evidence"))
        scene.collection.objects.link(camera)
        scene.camera = camera
        camera.data.type = "ORTHO"
        camera.data.ortho_scale = .42
    camera = scene.camera
    states = {o:o.hide_render for o in scene.objects if o.type=="MESH"}
    center = Vector((0.,-.012,1.505))
    skin.color = (.78,.58,.49,1.)
    bpy.data.objects["hair"].color = (.21,.14,.12,1.)
    bpy.data.objects["cloth1"].color = (.34,.43,.57,1.)
    for dress in ("skin","dressed"):
        if not corrected and dress=="dressed":
            continue
        for o,v in states.items():
            o.hide_render = v or (dress=="skin" and o!=skin)
        for label,offset in VIEWS.items():
            camera.location = center + Vector(offset)
            camera.rotation_euler = (center-camera.location).to_track_quat("-Z","Y").to_euler()
            scene.render.filepath = str(OUT/"renders"/f"{case}-{dress}-{'on' if corrected else 'off'}-{label}.png")
            bpy.ops.render.render(write_still=True)
    for o,v in states.items():
        o.hide_render = v


def area(xyz, faces):
    a,b,c = xyz[faces].transpose(1,0,2)
    return np.linalg.norm(np.cross(b-a,c-a),axis=1)*.5


def local_bvh(xyz, faces, *, region):
    if region:
        lo = xyz[faces].min(axis=1)
        hi = xyz[faces].max(axis=1)
        mask = ((lo[:,2]<1.515)&(hi[:,2]>1.430)&(lo[:,0]<.085)&(hi[:,0]>-.085))
        faces = faces[mask]
    return BVHTree.FromPolygons(xyz.tolist(),faces.tolist(),all_triangles=True)


def main():
    bpy.ops.wm.open_mainfile(filepath=str(ROOT/"BlackPrince_Master.blend"),load_ui=False)
    actual = sha(bpy.data.filepath)
    body = load_anatomy()
    assert actual==body.source_sha256
    detached = runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="cervical_detach")["detached"]
    ctx = bpy.context
    rig = detached(ctx.scene)
    if not isinstance(rig,bpy.types.Object):
        rig = next(o for o in ctx.scene.objects if o.type=="ARMATURE")
    skin = bpy.data.objects["body"]
    for key in tuple(skin.data.shape_keys.key_blocks)[1:]:
        key.value = 0.
    ctx.view_layer.update()
    motor = engine(body)
    model = motor.kinematics.anatomy
    surface = CervicalSurface(skin,rig)
    mirror(rig,motor)
    ctx.view_layer.update()
    neutral = coordinates(skin)
    garments = {n:(bpy.data.objects[n],triangles(bpy.data.objects[n])) for n in ("cloth1","hair")}
    faces = surface.faces
    base = area(neutral,faces)
    keep = base>1e-8
    assert bool(keep.any())

    def observations():
        xyz = coordinates(skin)
        ratios = area(xyz,faces)[keep]/base[keep]
        local = local_bvh(xyz,faces,region=False)
        return {"mesh_displacement_mm":float(np.linalg.norm(xyz-neutral,axis=1).max()*1000.),
                "patch_area_ratio_p05":float(np.percentile(ratios,5)),
                "patch_area_ratio_median":float(np.median(ratios)),
                "patch_area_ratio_p95":float(np.percentile(ratios,95)),
                "overlap_candidates":{n:len(local.overlap(local_bvh(coordinates(o),f,region=True)))
                                      for n,(o,f) in garments.items()}}

    times, cases, max_native_m = [], {}, 0.
    neutral_row = observations()
    requests = {}
    for key in (NECK,HEAD):
        for i,maximum in enumerate(LIMITS[key]):
            for sign in (-1,1):
                coords = tuple(float(sign*maximum) if n==i else 0. for n in range(3))
                requests[f"{key.split('.')[-1]}-{i}-{sign:+}"] = CervicalMove(
                    **{key.split(".")[-1]+"_deg":coords})
    requests["combined-extension"] = CervicalMove((15.,6.,-4.),(11.,17.,4.))
    requests["combined-rotation"] = CervicalMove((-6.,10.,6.),(-6.,22.,-5.))
    requests["thorax-and-arms"] = CervicalMove((9.,9.,2.),(-9.,-13.,3.),(2.,7.,1.))
    requests["orientation"] = None
    for name, request in requests.items():
        motor.reset("verify")
        mirror(rig,motor)
        extra = ()
        if name=="thorax-and-arms":
            extra = ArmMove(ElbowGoal(46.,-15.),ElbowGoal(58.,-10.),
                            ShoulderGoal(elevation_deg=109.,plane_deg=72.),
                            ShoulderGoal(elevation_deg=104.)).compile(motor).objectives
        if request is None:
            target = model.target_point(-27.,17.,1.32)
            neck,head,_ = model.aim(target,motor.state)
            request = CervicalMove(neck,head)
        result = motor.submit("verify",request.compile(extra))
        assert result.status=="accepted",(name,result)
        positions, applied = [], []
        for _ in range(160):
            if not motor.active:
                break
            start = perf_counter()
            result = motor.tick(1/30)
            mirror(rig,motor)
            applied.append(surface.update(ctx,motor)*1000.)
            ctx.view_layer.update()
            times.append((perf_counter()-start)*1000.)
            sample = coordinates(skin)
            positions.append(float(np.linalg.norm(sample-neutral,axis=1).max()*1000.))
            for k in (NECK,HEAD,CHEST,"helper.eye_l"):
                expected = rig.matrix_world @ Vector(motor.state.pose.transforms[k].position_m)
                native = rig.matrix_world @ rig.pose.bones[model.segments[k].bone].head
                max_native_m = max(max_native_m,(expected-native).length)
        assert result.status=="reached" and max(positions)>5.,(name,result,max(positions))
        corrected = observations()
        surface.shape.value = 0.
        ctx.view_layer.update()
        raw = observations()
        row = {"visited_samples":len(positions),"peak_displacement_mm":max(positions),
               "peak_corrective_mm":max(applied),"corrected":corrected,"raw":raw,"control":"PASS"}
        if name=="orientation":
            row["target_error_deg"] = model.error_deg(motor.state.pose.transforms,target)
            assert row["target_error_deg"] < .35
        if name in ("combined-extension","combined-rotation"):
            render(ctx,name,skin,False)
            surface.update(ctx,motor)
            render(ctx,name,skin,True)
        cases[name] = row
        print("UES24_CASE",name,round(row["peak_displacement_mm"],1),
              round(row["peak_corrective_mm"],3),corrected["overlap_candidates"],flush=True)

    motor.reset("verify")
    mirror(rig,motor)
    assert surface.update(ctx,motor)==0.
    ctx.view_layer.update()
    reset = float(np.max(np.linalg.norm(coordinates(skin)-neutral,axis=1)))
    assert reset < 2e-6 and max_native_m < 2e-5
    report = {"master_sha256":actual,"blender":bpy.app.version_string,"articulation":"PASS",
              "owner_verdict":"NOT TESTED","anatomical_qualification":"PENDING",
              "collision_qualification":"NOT QUALIFIED","affected_vertices":len(surface.ids),
              "native_position_max_error_m":max_native_m,"neutral_reset_max_error_m":reset,
              "neutral":neutral_row,"cases":cases,"samples":len(times),
              "motor_mirror_corrective_depsgraph_ms":{"median":float(np.median(times)),
                  "p95":float(np.percentile(times,95)),"max":max(times)}}
    surface.close()
    atomic_json(OUT/"cervical.json",report)


if __name__=="__main__":
    main()
