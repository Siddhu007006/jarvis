"""Reproduce the source marks in flat lighting with and without the skin texture."""
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from BlackPrince.face26r1.surface_study import DETACH,OUT,scene_setup
from BlackPrince.ues.publication import atomic_json,sha

ctx=bpy.context
DETACH(ctx.scene)
skin=bpy.data.objects["body"]
for key in list(skin.data.shape_keys.key_blocks)[1:]:
    key.value=0.
cam=scene_setup(ctx)
for o in ctx.scene.objects:
    if o.type=="MESH":
        o.hide_render=o!=skin
center=Vector((0.,-.038,1.387))
cam.location=center+Vector((.64,-1.,-.09))
cam.rotation_euler=(center-cam.location).to_track_quat("-Z","Y").to_euler()
scene=ctx.scene
scene.render.engine="BLENDER_WORKBENCH"
shading=scene.display.shading
shading.light="FLAT"
shading.show_shadows=False
shading.show_cavity=False
shading.single_color=(.8,.8,.8)
scene.render.film_transparent=False
out={}
for name,mode in (("flat-texture","TEXTURE"),("flat-uniform","SINGLE")):
    shading.color_type=mode
    p=OUT/"surface"/f"master-skin-{name}-quarter.png"
    scene.render.filepath=str(p)
    bpy.ops.render.render(write_still=True)
    image=bpy.data.images.load(str(p),check_existing=False)
    pix=np.array(image.pixels[:],dtype=float).reshape(image.size[1],image.size[0],4)
    sample={}
    for label,(x,y) in {"under_jaw":(247,166),"neck_control":(281,162),"lateral":(356,302),
                        "arm_control":(387,216)}.items():
        iy=image.size[1]-1-y
        sample[label]=np.round(pix[iy-2:iy+3,x-2:x+3,:3].mean(axis=(0,1)),5).tolist()
    out[name]={"png_sha256":sha(p),"image_rgb_float_neighborhoods":sample}
    bpy.data.images.remove(image)
atomic_json(OUT/"texture_probe.json",{"master_sha256":sha(bpy.data.filepath),
    "lighting":"Workbench FLAT with shadows and cavity off","source_skin_texture":"blackprince_skin.png",
    "samples":out})
