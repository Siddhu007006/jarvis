"""Compare native evaluated eye and lid geometry against bind in Blender."""
from pathlib import Path
import runpy
import sys
from time import perf_counter

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import EYES, EyeGoal, OcularMove, engine
from BlackPrince.eye25.surface import OcularSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, read, sha
from BlackPrince.ues2.blender_surface import coordinates

OUT = ROOT/"staging/UES-2.5/verification"


def render(ctx, name):
    scene = ctx.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    shade = scene.display.shading
    shade.light = "STUDIO"
    shade.color_type = "TEXTURE"
    shade.show_cavity = False
    for o in scene.objects:
        if o.type=="MESH" and o.name not in ("body","hair","cloth1"):
            o.hide_render = True
    for m in bpy.data.materials:
        if m.node_tree:
            image = next((n for n in m.node_tree.nodes if n.type=="TEX_IMAGE" and n.image),None)
            if image:
                m.node_tree.nodes.active = image
    scene.render.resolution_x,scene.render.resolution_y = 500,340
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    if scene.camera is None or scene.camera.name!="Ocular proof":
        o = bpy.data.objects.new("Ocular proof",bpy.data.cameras.new("Ocular proof"))
        scene.collection.objects.link(o)
        scene.camera = o
        o.data.type = "ORTHO"
        o.data.ortho_scale = .188
    center = Vector((0.,-.063,1.557))
    for view,offset in {"front":(0.,-1.,0.),"quarter":(.47,-1.,.07)}.items():
        o = scene.camera
        o.location = center+Vector(offset)
        o.rotation_euler = (center-o.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath = str(OUT/"renders"/f"{name}-{view}.png")
        bpy.ops.render.render(write_still=True)


def main():
    bpy.ops.wm.open_mainfile(filepath=str(ROOT/"BlackPrince_Master.blend"),load_ui=False)
    body = load_anatomy()
    master = sha(bpy.data.filepath)
    assert master==body.source_sha256
    ctx = bpy.context
    detach = runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="eye_detach")["detached"]
    rig = detach(ctx.scene)
    skin = bpy.data.objects["body"]
    for k in list(skin.data.shape_keys.key_blocks)[1:]:
        k.value=0.
    motor = engine(body)
    model = motor.kinematics.anatomy
    surface = OcularSurface(skin)
    mirror(rig,motor)
    surface.update(motor)
    ctx.view_layer.update()
    neutral = coordinates(skin)
    faces=triangles(skin)
    audit=read(OUT/"rig.json")
    parts={}
    for channel in EYES:
        name = model.segments[channel].bone
        ids = np.asarray(audit["ocular"][name]["rigid_ids"])
        sign = 1 if channel==EYES[0] else -1
        inside = ((neutral[:,0]*sign>.008)&(neutral[:,0]*sign<.073)
                  &(neutral[:,2]>1.513)&(neutral[:,2]<1.607)&(neutral[:,1]<-.055))
        eyef = faces[np.isin(faces,ids).all(axis=1)]
        rimf = faces[inside[faces].all(axis=1)&~np.isin(faces,ids).any(axis=1)]
        parts[channel]=(ids,eyef,rimf)

    def observe():
        xyz = coordinates(skin)
        out = {}
        for channel,(ids,iris,rim) in parts.items():
            def tree(rows):
                return BVHTree.FromPolygons(xyz.tolist(),rows.tolist(),all_triangles=True)
            out[channel]={"forward_excursion_mm":float(1000.*(neutral[ids,1]-xyz[ids,1]).max()),
                          "mesh_displacement_mm":float(1000.*np.linalg.norm(xyz[ids]-neutral[ids],axis=1).max()),
                          "eye_rim_overlap_candidates":len(tree(iris).overlap(tree(rim)))}
        return out

    def measured_case(name, request, extras=(), *, capture=False, retain=False):
        if not retain:
            motor.reset("verify")
        result=motor.submit("verify",request.compile(model,extras))
        assert result.status=="accepted",(name,result)
        moves,fixation,times = [],[],[]
        for _ in range(180):
            if not motor.active:
                break
            start=perf_counter()
            result=motor.tick(1/30)
            mirror(rig,motor)
            surface.update(motor)
            ctx.view_layer.update()
            times.append(1000.*(perf_counter()-start))
            data=model.feedback(motor.state)
            if data["point_m"]:
                fixation.append(max(v["fixation_error_deg"] for v in data["sides"].values()))
            xyz=coordinates(skin)
            moves.append(float(np.linalg.norm(xyz-neutral,axis=1).max()))
            for k in EYES:
                p=rig.pose.bones[model.segments[k].bone].head
                assert (p-Vector(motor.state.pose.transforms[k].position_m)).length<2e-6
        assert result.status=="reached" and max(moves)>.0004,(name,result,moves)
        samples.extend(times)
        results[name]={"end":model.feedback(motor.state),"samples":len(times),
                       "peak_mesh_motion_mm":max(moves)*1000.,
                       "max_path_fixation_error_deg":max(fixation,default=None),"surface":observe()}
        if capture:
            render(ctx,name)
        print("UES25",name,len(times),round(max(moves)*1000.,2),flush=True)

    (OUT/"renders").mkdir(exist_ok=True)
    base=observe()
    samples,results=[],{}
    render(ctx,"neutral")
    for key in ("left","right"):
        for i,(a,b) in enumerate(((12.,0.),(-12.,0.),(0.,9.),(0.,-9.),(8.,5.))):
            measured_case(f"{key}-{i}",OcularMove(**{key:EyeGoal(a,b)}),capture=i==0)
    measured_case("half-lids",OcularMove(EyeGoal(closure=.5),EyeGoal(closure=.5)),capture=True)
    measured_case("closed-lids",OcularMove(EyeGoal(closure=1.),EyeGoal(closure=1.)),capture=True)
    measured_case("left-closed",OcularMove(left=EyeGoal(closure=1.)),capture=True)
    measured_case("right-closed",OcularMove(right=EyeGoal(closure=1.)),capture=True)
    measured_case("near",OcularMove(point_m=model.point(0.,0.,.25),fixation=True),capture=True)
    measured_case("far",OcularMove(point_m=model.point(2.,1.,1.8),fixation=True),capture=True,retain=True)
    measured_case("pursuit",OcularMove(point_m=model.point(-6.,3.,.77),fixation=True),retain=True)
    ext=CervicalMove(neck_deg=(3.,3.,1.),head_deg=(-1.,-5.,0.)).compile().objectives
    measured_case("head-changes-under-fixation",OcularMove(),ext,retain=True)
    assert results["head-changes-under-fixation"]["max_path_fixation_error_deg"]<1e-4
    motor.reset("verify")
    mirror(rig,motor)
    surface.update(motor)
    ctx.view_layer.update()
    reset=float(np.abs(coordinates(skin)-neutral).max())
    assert reset<2e-6,reset
    atomic_json(OUT/"ocular.json",{"master_sha256":master,"articulation":"PASS","cases":results,
                "samples":len(samples),"neutral_surface":base,"neutral_reset_m":reset,
                "lid_support":{k:len(v) for k,v in surface.support.items()},
                "timing_ms":{"median":float(np.median(samples)),"p95":float(np.percentile(samples,95.)),
                             "max":max(samples)}})
    surface.close()


if __name__=="__main__":
    main()
