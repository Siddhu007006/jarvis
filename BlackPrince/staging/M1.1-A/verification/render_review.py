"""Render matched four-view checkpoints and an actual raised/lowered shoulder preview."""
import sys
from pathlib import Path

import bpy
from mathutils import Vector

STAGE=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(STAGE/"movement_lab"))
from black_prince_movement_lab.motion import get_motion
from black_prince_movement_lab.structural_shoulder import Structure,drive
from black_prince_movement_lab.shoulder_lab import sweep_controls

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
for o in bpy.context.scene.objects:
    if o.type=="MESH" and o.name.startswith("BP8 "):
        o.hide_render=True
    elif o.type=="MESH":
        o.hide_render=False
m.apply({s:{"elbow":14} for s in "LR"})
a=Structure(m)
sc=bpy.context.scene
sc.render.engine="BLENDER_WORKBENCH"
sc.render.resolution_x=512;sc.render.resolution_y=460;sc.render.resolution_percentage=100
sc.render.image_settings.file_format="PNG"
light=sc.display.shading
light.color_type="OBJECT";light.light="STUDIO";light.show_shadows=False
light.show_cavity=True;light.cavity_type="BOTH"
for n,c in {"body":(.72,.51,.39,1.),"cloth1":(.24,.44,.61,1.),
            "hair":(.20,.20,.24,1.),"metal":(.38,.29,.24,1.),"emote":(.28,.23,.20,1.)}.items():
    bpy.data.objects[n].color=c
cam=bpy.data.objects.new("Structural review",bpy.data.cameras.new("Structural review"))
sc.collection.objects.link(cam);sc.camera=cam
cam.data.type="ORTHO"
folder=STAGE/"verification"/"review_handoff"
folder.mkdir(exist_ok=True)


def hide(skin):
    for o in sc.objects:
        if o.type=="MESH":
            o.hide_render=(o.name!="body") if skin else o.name.startswith("BP8 ")


def aim(side,direction,scale):
    centers=[m.bones["arm_Upper_"+s].head.copy() for s in ("LR" if side=="B" else side)]
    focus=sum(centers,Vector())/len(centers)+Vector((0,-.014,-.02))
    cam.data.ortho_scale=scale
    cam.location=focus+Vector(direction).normalized()*2.5
    cam.rotation_euler=(focus-cam.location).to_track_quat("-Z","Y").to_euler()


def write(path):
    sc.render.filepath=str(path)
    bpy.ops.render.render(write_still=True)


still_views={"front":(0,-1,0),"rear":(0,1,0),"side":(1,0,0),"3q":(.72,-1,.12)}
for name,case,side,angles in (("left_forward","L_forward","L",(0,95,150,170,175)),
                              ("right_forward","R_forward","R",(95,150,160,175)),
                              ("both_lateral","B_lateral","B",(90,160,170,175))):
    for angle in angles:
        request=sweep_controls(case,angle/350.)
        for kind in ("matched_baseline","corrected"):
            on=kind=="corrected"
            drive(m,a,request,mix=float(on),weld=on)
            for variant in ("skin","dressed"):
                hide(variant=="skin")
                for label,direction in still_views.items():
                    sign=-1 if side=="R" else 1
                    aim(side,(direction[0]*sign,*direction[1:]),.47 if side=="B" else .30)
                    write(folder/f"{name}_{angle:03}_{kind}_{variant}_{label}.png")
        print("M1A_STILLS",name,angle,flush=True)

# Motion review, sampled every 3.5 degrees on the rise and descent.
sc.render.resolution_x=416;sc.render.resolution_y=368
for tag,case,side,direction in (("forward_skin","L_forward","L",(1,0,0)),
                               ("lateral_dressed","B_lateral","B",(.72,-1,.12))):
    for kind in ("matched_baseline","corrected"):
        target=folder/f"{tag}_{kind}"
        target.mkdir(exist_ok=True)
        hide(tag.endswith("skin"))
        on=kind=="corrected"
        for n in range(101):
            drive(m,a,sweep_controls(case,n/100.),mix=float(on),weld=on)
            aim(side,direction,.54 if side=="B" else .35)
            write(target/f"{n:03}.png")
        print("M1A_VIDEO_FRAMES",tag,kind,101,flush=True)
