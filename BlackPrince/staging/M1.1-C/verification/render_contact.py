"""Render the saved stage with identical viewpoints for guarded and raw reaches."""
from pathlib import Path
import sys

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE),str(HERE.parent/"movement_lab")]
from black_prince_movement_lab.contact_motion import preset, SIDES
from black_prince_movement_lab.motion import get_motion
from mesh_screen import bind_controller

m = get_motion()
c = bind_controller(m)
sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"
sc.render.resolution_x = 470
sc.render.resolution_y = 455
sc.render.resolution_percentage = 100
sc.render.image_settings.file_format = "PNG"
shade = sc.display.shading
shade.light = "STUDIO"
shade.color_type = "OBJECT"
shade.show_shadows = False
shade.show_cavity = True
shade.cavity_type = "BOTH"
shade.background_type = "WORLD"
m.body.color = (.78,.56,.48,1.)
m.cloth.color = (.235,.305,.410,1.)
for ob in sc.objects:
    if ob.type=="MESH" and ob.name.startswith("BP8 "):
        ob.hide_render = True
cam = bpy.data.objects.new("Contact inspection",bpy.data.cameras.new("Contact inspection"))
sc.collection.objects.link(cam)
sc.camera = cam
cam.data.type = "ORTHO"
folder = HERE/"review"
folder.mkdir(exist_ok=True)

for key,sides in (("skirt_probe",("L",)),("rear_probe",("R",)),("hips",SIDES),("across",("L",)),("rear",SIDES)):
    request,touch = preset(key,sides)
    for handling in ((False,True) if key.endswith("probe") else (True,)):
        c.display(c.seed)
        plan = c.plan(request,contacts=touch,handling=handling)
        for fraction in ((.33,.67,1.) if key=="rear" else (1.,)):
            c.display(plan.poses[round(fraction*(len(plan.poses)-1))])
            for view,direction in (("front",(0,-1,.08)),("rear",(0,1,.08)),("side",(1,0,.12)),("3q",(.78,-1,.28))):
                center = Vector((0,0,1.18 if key=="across" else 1.105))
                cam.location = center+Vector(direction).normalized()*2
                cam.rotation_euler = (center-cam.location).to_track_quat("-Z","Y").to_euler()
                cam.data.ortho_scale = .87 if key=="across" else .79
                variant = "guarded" if handling else "raw"
                sc.render.filepath = str(folder/f"{key}_{variant}_{round(fraction*100)}_{view}.png")
                bpy.ops.render.render(write_still=True)
    print("C_RENDERED",key,flush=True)

