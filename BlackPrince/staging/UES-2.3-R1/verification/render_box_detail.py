"""Supplementary box render with the wire width baked at scene scale."""
from pathlib import Path
import runpy
import sys

import bpy
from mathutils import Matrix

sys.dont_write_bytecode=True
root=Path(__file__).resolve().parents[3]
ns=runpy.run_path(str(root/"hand23r1/verify.py"),run_name="r1_box_detail")
g=ns["render"].__globals__
make=g["prop_mesh"]


def wire(spec):
    obj=make(spec)
    if spec.shape.kind=="box":
        obj.data.transform(Matrix.Diagonal((*obj.scale,1.)))
        obj.scale=(1.,1.,1.)
    return obj


g["prop_mesh"]=wire
from BlackPrince.hand23.profile import HandMove
from BlackPrince.hand23r1.grasp import ObjectGoal
from BlackPrince.hand23r1.mesh import MeshProbe

bpy.ops.wm.open_mainfile(filepath=str(g["MASTER"]),use_scripts=False)
ctx=bpy.context
rig=g["DETACH"](ctx.scene)
skin=bpy.data.objects["body"]
for obj in ctx.scene.objects:
    if obj.type=="MESH" and obj.data.shape_keys:
        for key in tuple(obj.data.shape_keys.key_blocks)[1:]:
            key.value=0.
ctx.view_layer.update()
m=g["engine"](g["load_anatomy"]())
model=m.kinematics.anatomy
shape=g["Corrective"](skin,rig,model)
frame=model.hands["right"]
probes=MeshProbe(skin,frame,g["coordinates"](skin))
p=g["supported_plan"](model,"right",ObjectGoal("box",.021,.041,-16.,-.002),skin_fit=probes.skin_fit)
g["step"](ctx,rig,m,shape,HandMove(right=p.approach_hand,arm=p.approach,speed=.50))
g["step"](ctx,rig,m,shape,HandMove(right=p.seat_hand,arm=p.closure,speed=.50))
g["step"](ctx,rig,m,shape,HandMove(right=p.hand,speed=.50))
wrist=m.state.pose.transforms[frame.wrist]
for mode in ("skin","dressed"):
    g["render"](ctx,skin,frame,wrist,"box-detail",p.fixture,mode=mode)
shape.close()
