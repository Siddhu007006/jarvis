"""Identify the source component visible in the reported shaded orbital fold."""
from pathlib import Path
import sys

import bpy
from mathutils.bvhtree import BVHTree
from mathutils import Vector
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.face26.profile import FaceMove,FaceSide,engine
from BlackPrince.face26r1.surface import CalibratedSurface
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.hand23.surface import mirror
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json,read
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.6-R2/verification"
ctx=bpy.context
rig=DETACH(ctx.scene)
skin=bpy.data.objects["body"]
for k in tuple(skin.data.shape_keys.key_blocks)[1:]:
    k.value=0.
motor=engine(load_anatomy())
shape=CalibratedSurface(skin)
item=FaceMove(FaceSide(),FaceSide()).compile(OcularMove(EyeGoal(closure=.68),EyeGoal(closure=.28))
                            .compile(motor.kinematics.anatomy).objectives)
assert motor.submit("probe",item).status=="accepted"
while motor.active:
    motor.tick(.04)
mirror(rig,motor)
shape.update(motor)
ctx.view_layer.update()
world=coordinates(skin)
faces=triangles(skin)
vh=BVHTree.FromPolygons(world.tolist(),faces.tolist(),all_triangles=True)
binding=read(OUT/"audit.json")
membership={i:(len(c["ids"]),c["ids"][0]) for c in binding["islands"] for i in c["ids"]}
probes={}
for x,y in ((325,153),(346,151),(359,166),(368,139),(376,150),(387,154),(407,155),
            (418,171),(398,174),(388,187),(358,185),(350,127),(411,126),(340,210)):
    px=(x+.5-252)*.194/504
    pz=1.553+(221-y-.5)*.194/504
    point,normal,index,d=vh.ray_cast(Vector((px,-1.,pz)),Vector((0.,1.,0.)))
    if index is None:
        continue
    ids=faces[index].tolist()
    probes[f"{x},{y}"]={"ids":ids,"islands":[membership.get(i) for i in ids],"hit":list(point),
                         "bind":shape.basis[ids].tolist(),"posed":world[ids].tolist(),
                         "normal":list(normal)}
atomic_json(OUT/"rim_probe.json",probes)
print("UES26R2_RAY",[(k,v["islands"][0]) for k,v in probes.items()],flush=True)
