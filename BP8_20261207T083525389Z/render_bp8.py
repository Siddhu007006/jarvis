"""Render endpoint and failure witnesses plus a short playable chapter reel."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

OUT=Path(sys.argv[sys.argv.index("--")+1])
MODE=sys.argv[sys.argv.index("--")+2]
D=json.loads((OUT/"clips.json").read_text())
bpy.ops.wm.open_mainfile(filepath=str(OUT/D["master"]),use_scripts=False)
SC=bpy.context.scene
RIG=bpy.data.objects["Armature"]
SC.render.engine="BLENDER_WORKBENCH"
SC.render.resolution_x=480
SC.render.resolution_y=416
SC.render.resolution_percentage=100
SC.render.image_settings.file_format="PNG"
SC.render.film_transparent=False
S=SC.display.shading
S.light="STUDIO"
S.color_type="OBJECT"
S.show_shadows=True
S.show_cavity=True
S.cavity_type="BOTH"
S.show_specular_highlight=True
for n,color in {"body":(.68,.52,.40,1.),"cloth1":(.22,.36,.48,1.),"metal":(.65,.61,.40,1.),
                "hair":(.29,.24,.26,1.)}.items():
    bpy.data.objects[n].color=color
CAM=SC.camera
CAM.hide_set(False)
ANGLES={"front":(0,-1,0),"side":(1,0,.06),"three_quarter":(.72,-1,.14),"rear":(0,1,.02)}
SELECTED={
    "shoulders":("Overhead reach","Circumduction"),
    "forearms":("Elbow flexion","Distributed twist helper"),
    "wrists":("Wrist circumduction","Wrist with partly curled fingers"),
    "left_fingers":("Index PIP flexion","Thumb contact with index"),
    "right_fingers":("Little DIP flexion","Thumb circumduction"),
    "gestures":("Victory","Precision pinch"),
    "bilateral":("Chest-level clap","Absolute Cinema"),
    "stress":("Deterministic mixed sample 01","Deterministic mixed sample 14"),
}


def hand_view(c):
    return c["category"].endswith("fingers") or c["category"] in {"gestures","wrists"}


def shot(c,frame,path,angle="three_quarter",focus=None):
    SC.frame_set(frame); bpy.context.view_layer.update()
    if focus:
        obj=bpy.data.objects[focus["mesh"]].evaluated_get(bpy.context.evaluated_depsgraph_get())
        target=sum((obj.matrix_world@obj.data.vertices[i].co for i in focus["ids"]),Vector((0,0,0)))/len(focus["ids"])
        delta=Vector((.8 if target.x>0 else -.8,-1,.28))
        width=.37
    elif hand_view(c):
        side=c["side"]
        hand=RIG.pose.bones[f"hand_{side}"]
        finger=RIG.pose.bones[f"middle1_{side}"]
        target=(hand.head.lerp(finger.tail,.67))
        outward=(hand.matrix.to_quaternion()@Vector((0,0,-1))).normalized()
        if angle=="side":
            delta=(finger.tail-finger.head).cross(outward).normalized()+.30*outward
        elif angle=="rear":
            delta=-outward+Vector((.18,-.28,.1))
        else:
            delta=outward+Vector((.34 if side=="L" else -.34,-.37,.16))
        width=.305
    else:
        target=Vector((0,-.035,1.37))
        width=1.52
        delta=Vector(ANGLES[angle])
        if c["side"]=="R":
            delta.x=-delta.x
    CAM.data.ortho_scale=width
    CAM.location=target+4*delta.normalized()
    CAM.rotation_euler=(target-CAM.location).to_track_quat("-Z","Y").to_euler()
    SC.render.filepath=str(path)
    bpy.ops.render.render(write_still=True)


def endpoints():
    folder=OUT/"endpoint_renders"
    folder.mkdir(exist_ok=True)
    lookup={}
    for i,c in enumerate(D["catalog"],1):
        loc=folder/f"{i:03d}.png"
        shot(c,c["peak"],loc)
        lookup[c["id"]]={"frame":c["peak"],"render":str(loc.relative_to(OUT))}
        if i%50==0:
            print("BP8_RENDER_ENDPOINTS",i,flush=True)
    (OUT/"endpoint_renders.json").write_text(json.dumps(lookup,indent=2))


def witnesses():
    report=json.loads((OUT/"automated_qualification.json").read_text())
    by_id={s["id"]:s for s in report["cases"]}
    folder=OUT/"witness_renders"
    folder.mkdir(exist_ok=True)
    lookup={}
    for i,c in enumerate(D["catalog"],1):
        row=by_id[c["id"]]
        selected=c["title"] in SELECTED.get(c["category"],()) and c["side"]!="R"
        frame=row["witness_frame"]
        if selected or row["verdict"]=="FAIL" and frame!=c["peak"]:
            angles=("front","side","three_quarter") if selected else ("three_quarter",)
            paths=[]
            for a in angles:
                path=folder/f"{i:03d}_{frame:05d}_{a}.png"
                shot(c,frame,path,a)
                paths.append(str(path.relative_to(OUT)))
            lookup[c["id"]]={"frame":frame,"renders":paths}
    (OUT/"witness_renders.json").write_text(json.dumps(lookup,indent=2))


def reel():
    folder=OUT/"reel_frames"
    folder.mkdir(exist_ok=True)
    records=[]
    i=0
    SC.render.resolution_x=600
    SC.render.resolution_y=492
    for cat,names in SELECTED.items():
        for name in names:
            c=next(c for c in D["catalog"] if c["category"]==cat and c["title"]==name)
            sample=range(c["start"],c["end"]+1,3)
            for f in sample:
                i+=1
                path=folder/f"{i:05d}.png"
                shot(c,f,path)
                records.append({"n":i,"frame":f,"name":name,"category":cat,"side":c["side"]})
    (OUT/"reel_index.json").write_text(json.dumps(records,indent=2))
    print("BP8_REEL",i,flush=True)


def failure_closeups():
    d=json.loads((OUT/"automated_qualification.json").read_text())
    details=json.loads((OUT/"exact_failure_witnesses.json").read_text())
    folder=OUT/"failure_closeups"
    folder.mkdir(exist_ok=True)
    lookup={}
    for i,(c,result) in enumerate(zip(D["catalog"],d["cases"]),1):
        if result["verdict"]!="FAIL":
            continue
        w=details[c["id"]]["geometry"]
        frame=result["witness_frame"]
        focus=None
        if "source_vertex" in w:
            # Use the source vertex's mesh identity from the exact witness.
            focus={"mesh":w.get("source_mesh","body"),"ids":[w["source_vertex"]]}
        elif "worst_edge" in w:
            focus={"mesh":"body","ids":w["worst_edge"]}
        elif "armhole" in result["witness_joint"]:
            focus={"mesh":"body","ids":[4223 if result["witness_joint"].startswith("L") else 4446]}
        path=folder/f"{i:03d}_{frame:05d}.png"
        shot(c,frame,path,focus=focus)
        lookup[c["id"]]={"frame":frame,"render":str(path.relative_to(OUT))}
    (OUT/"failure_closeups.json").write_text(json.dumps(lookup,indent=2))
    print("BP8_FAILURE_CLOSEUPS",len(lookup))


if MODE=="endpoints":
    endpoints()
elif MODE=="reel":
    reel()
elif MODE=="failures":
    failure_closeups()
else:
    witnesses()

