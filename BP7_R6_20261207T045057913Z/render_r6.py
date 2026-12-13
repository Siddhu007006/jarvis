"""Render matched close-ups and source-only mesh isolation views in Blender."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

OUT, LABEL = (sys.argv[sys.argv.index("--")+1:])[:2]
OUT = Path(OUT)
SC = bpy.context.scene

POSES = ((19,"L"),(28,"L"),(37,"L"),(37,"R"),(46,"L"),(73,"L"),(85,"L"),
         (145,"R"),(157,"R"),(229,"L"),(265,"L"),(274,"L"),(283,"L"),(283,"R"),(301,"L"))
ANGLES=("front","side","three_quarter")


def setup():
    cam_data=bpy.data.cameras.new("Shoulder close-up")
    cam=bpy.data.objects.new("Shoulder close-up",cam_data)
    SC.collection.objects.link(cam)
    SC.camera=cam
    cam_data.type="ORTHO"
    cam_data.ortho_scale=.392
    SC.render.engine="BLENDER_WORKBENCH"
    SC.render.resolution_x=650
    SC.render.resolution_y=600
    SC.render.resolution_percentage=100
    SC.render.image_settings.file_format="PNG"
    SC.render.film_transparent=False
    shade=SC.display.shading
    shade.light="STUDIO"
    shade.color_type="MATERIAL"
    shade.show_shadows=True
    shade.show_cavity=True
    shade.cavity_type="BOTH"
    return cam


def target_view(cam, side, angle):
    sign=1 if side=="L" else -1
    focus=Vector((sign*.136,-.007,1.383))
    path={"front":(0,-1,0),"side":(sign,0,0),"three_quarter":(.72*sign,-1,.04)}
    cam.location=focus+2*Vector(path[angle]).normalized()
    cam.rotation_euler=(focus-cam.location).to_track_quat("-Z","Y").to_euler()
    bpy.context.view_layer.update()


def save_png(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    SC.render.filepath=str(path)
    bpy.ops.render.render(write_still=True)


def isolation(cam, folder):
    shade=SC.display.shading
    shade.color_type="OBJECT"
    shade.show_shadows=False
    shade.show_cavity=False
    appearances={"body":(.75,.48,.31,1),"cloth1":(.19,.46,.68,1),"hair":(.22,.26,.27,1),
                 "emote":(.45,.22,.15,1),"metal":(.59,.44,.18,1)}
    for name,color in appearances.items():
        bpy.data.objects[name].color=color
    meshes={o.name:o for o in SC.objects if o.type=="MESH"}
    for f in (37,73,283):
        SC.frame_set(f)
        target_view(cam,"L","three_quarter")
        for label,visible in (("color",set(meshes)),("skin",{"body"}),("clothing",{"cloth1","metal"})):
            for name,obj in meshes.items():
                obj.hide_render=name not in visible
            save_png(folder/f"{f:03d}_{label}.png")
        for obj in meshes.values():
            obj.hide_render=False


def main():
    camera=setup()
    dest=OUT/"renders"/LABEL
    for frame,side in POSES:
        SC.frame_set(frame)
        for angle in ANGLES:
            target_view(camera,side,angle)
            save_png(dest/f"{frame:03d}_{side}_{angle}.png")
    print("R6_RENDERED",LABEL,len(POSES)*len(ANGLES),flush=True)
    if "isolation" in sys.argv[sys.argv.index("--")+3:]:
        isolation(camera,dest/"isolation")


if __name__=="__main__":
    main()

