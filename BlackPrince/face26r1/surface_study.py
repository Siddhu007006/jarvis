"""Trace the reported neck and chest colors to the actual source surfaces."""
from collections import Counter
from pathlib import Path
import runpy
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))

from BlackPrince.eye25.profile import EyeGoal,OcularMove,engine as eye_engine
from BlackPrince.eye25.surface import OcularSurface
from BlackPrince.face26.profile import FaceSide,FaceMove,engine as face_engine
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import LAB, MASTER, SOURCES, atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.6-R1/verification"
DETACH=runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="surface_detach")["detached"]
BODY=load_anatomy()
COLORS={"body":(.90,.19,.12,1.),"cloth1":(.15,.32,.86,1.),
        "hair":(.26,.16,.27,1.),"metal":(.22,.65,.36,1.),"emote":(.80,.78,.18,1.)}


def source_materials(scene):
    out={}
    for name in COLORS:
        obj=scene.objects.get(name)
        if not obj:
            continue
        mesh=obj.data
        row={}
        for slot in obj.material_slots:
            m=slot.material
            if not m:
                continue
            t=m.node_tree
            row[m.name]={"images":[{"name":n.image.name,"size":tuple(n.image.size),
                                     "packed":bool(n.image.packed_file),"color_space":n.image.colorspace_settings.name}
                       for n in t.nodes if n.type=="TEX_IMAGE" and n.image] if t else [],
                "links":[[a.from_node.type,a.from_socket.name,a.to_node.type,a.to_socket.name] for a in t.links] if t else [],
                "surface_method":m.surface_render_method,
                "polygon_count":sum(obj.material_slots[p.material_index].material==m for p in mesh.polygons)}
        mesh.calc_loop_triangles()
        out[name]={"materials":row,"colors":list(mesh.color_attributes.keys()),
                   "uv_layers":list(mesh.uv_layers.keys()),"corner_normals":len(mesh.corner_normals),
                   "modifiers":[m.type for m in obj.modifiers]}
    return out


def scene_setup(ctx):
    scene=ctx.scene
    cam=bpy.data.objects.new("Surface evidence camera",bpy.data.cameras.new("Surface evidence camera"))
    scene.collection.objects.link(cam)
    scene.camera=cam
    cam.data.type="ORTHO"
    cam.data.ortho_scale=.47
    for o in scene.objects:
        if o.type=="MESH":
            o.hide_render=o.name not in COLORS
            if o.name in COLORS:
                o.color=COLORS[o.name]
                o.hide_set(False)
    for m in bpy.data.materials:
        if m.node_tree:
            texture=next((n for n in m.node_tree.nodes if n.type=="TEX_IMAGE" and n.image),None)
            if texture:
                m.node_tree.nodes.active=texture
    scene.render.resolution_x=492
    scene.render.resolution_y=490
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    scene.view_settings.view_transform="Standard"
    scene.render.film_transparent=False
    if scene.world is None:
        scene.world=bpy.data.worlds.new("Evidence ambient")
    scene.world.use_nodes=True
    world=scene.world.node_tree
    bg=next((n for n in world.nodes if n.type=="BACKGROUND"),None)
    if bg:
        bg.inputs["Color"].default_value=(.14,.14,.14,1.)
        bg.inputs["Strength"].default_value=.6
    for i,(p,energy,size) in enumerate((((-1.,-1.7,2.2),185.,1.9),((1.,-.65,1.69),95.,1.5))):
        light=bpy.data.lights.new(f"Surface key {i}","AREA")
        light.energy,light.size=energy,size
        o=bpy.data.objects.new(light.name,light)
        scene.collection.objects.link(o)
        o.location=p
        o.rotation_euler=(Vector((0.,0.,1.42))-o.location).to_track_quat("-Z","Y").to_euler()
    return cam


def collect(ctx):
    points={}
    for key in ("body","cloth1","metal"):
        o=ctx.scene.objects.get(key)
        if o:
            points[key]=coordinates(o)
    return points


def lower_diff(reference,current):
    stats={}
    for n,old in reference.items():
        xyz=current[n]
        mask=old[:,2]<1.490
        stats[n]={"tested_vertices":int(mask.sum()),
                  "peak_delta_mm":float(1000.*np.linalg.norm(xyz[mask]-old[mask],axis=1).max(initial=0))}
    return stats


def posed(ctx,rig,label):
    if label=="earlier":
        motor=eye_engine(BODY)
        shape=OcularSurface(bpy.data.objects["body"])
        goal=OcularMove(EyeGoal(3.,-2.,.75),EyeGoal(3.,-2.,.30)).compile(motor.kinematics.anatomy)
    else:
        motor=face_engine(BODY)
        shape=FacialSurface(bpy.data.objects["body"])
        face=FaceMove(FaceSide(inner_raise=.8,cheek_raise=.9),FaceSide(brow_lower=.8,nose_wrinkle=.7))
        eye=OcularMove(EyeGoal(3.,-2.,.75),EyeGoal(3.,-2.,.30))
        goal=face.compile(eye.compile(motor.kinematics.anatomy).objectives)
    assert motor.submit("study",goal).status=="accepted"
    while motor.active:
        motor.tick(.04)
    mirror(rig,motor)
    shape.update(motor)
    ctx.view_layer.update()
    return motor,shape


def capture(ctx,camera,label,mode,view="quarter",skin=False):
    scene=ctx.scene
    center=Vector((0.,-.038,1.387))
    heading={"front":(0.,-1.,-.07),"quarter":(.64,-1.,-.09)}[view]
    camera.location=center+Vector(heading)
    camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
    worn={o:o.hide_render for o in scene.objects if o.type=="MESH"}
    if skin:
        for o in worn:
            o.hide_render=o.name!="body"
    if mode=="material":
        scene.render.engine="BLENDER_EEVEE"
    else:
        scene.render.engine="BLENDER_WORKBENCH"
        scene.display.shading.color_type="OBJECT" if mode=="id" else "TEXTURE"
        scene.display.shading.light="FLAT" if mode=="id" else "STUDIO"
        scene.display.shading.show_shadows=mode!="id"
        scene.display.shading.show_cavity=False
    scene.render.filepath=str(OUT/"surface"/f"{label}-{mode}-{view}.png")
    bpy.ops.render.render(write_still=True)
    for o,value in worn.items():
        o.hide_render=value


def body_garment_overlap(ctx):
    parts=[]
    masked=[]
    for n in ("body","cloth1"):
        o=ctx.scene.objects[n]
        xyz=coordinates(o)
        o.data.calc_loop_triangles()
        faces=np.array([tuple(t.vertices) for t in o.data.loop_triangles])
        centroids=xyz[faces].mean(axis=1)
        mask=(centroids[:,2]>1.24)&(centroids[:,2]<1.490)&(abs(centroids[:,0])<.22)
        masked.append(centroids[mask])
        faces=faces[mask]
        parts.append(BVHTree.FromPolygons(xyz.tolist(),faces.tolist(),all_triangles=True))
    result=Counter()
    for i,j in parts[0].overlap(parts[1]):
        x,_,z=masked[0][i]
        region="collar" if z>=1.41 and abs(x)<.099 else "left_lateral" if x>0 else "right_lateral"
        result[region]+=1
    return dict(result)


def main():
    (OUT/"surface").mkdir(exist_ok=True)
    rows={}
    for code,source in (("master",SOURCES[MASTER]),("pinned_lab",SOURCES[LAB])):
        bpy.ops.wm.open_mainfile(filepath=str(source),load_ui=False)
        ctx=bpy.context
        rig=DETACH(ctx.scene)
        for key in tuple(bpy.data.objects["body"].data.shape_keys.key_blocks)[1:]:
            key.value=0.
        cam=scene_setup(ctx)
        ctx.view_layer.update()
        neutral=collect(ctx)
        rows[code]={"file_sha256":sha(source),"materials":source_materials(ctx.scene),
                    "neutral_body_cloth_overlap_candidates":body_garment_overlap(ctx)}
        for view in ("front","quarter"):
            capture(ctx,cam,code+"-neutral","solid",view)
        capture(ctx,cam,code+"-neutral","material")
        if code=="master":
            capture(ctx,cam,"master-skin-only","solid",skin=True)
            capture(ctx,cam,"master-skin-only","material",skin=True)
            capture(ctx,cam,"master-neutral","id")
            capture(ctx,cam,"master-neutral","id","front")
            continue
        for label in ("earlier","ues26"):
            motor,shape=posed(ctx,rig,label)
            rows[label]={"lower_pose_delta":lower_diff(neutral,collect(ctx)),
                         "body_cloth_overlap_candidates":body_garment_overlap(ctx)}
            capture(ctx,cam,label+"-articulated","solid")
            if label=="ues26":
                capture(ctx,cam,label+"-articulated","material")
                shape.corrective=False
                shape.update(motor)
                ctx.view_layer.update()
                rows[label]["lower_pose_delta_corrective_off"]=lower_diff(neutral,collect(ctx))
                capture(ctx,cam,label+"-corrective-off","solid")
            motor.reset("study")
            mirror(rig,motor)
            shape.close()
            ctx.view_layer.update()
    atomic_json(OUT/"surface_study.json",rows)


if __name__=="__main__":
    main()
