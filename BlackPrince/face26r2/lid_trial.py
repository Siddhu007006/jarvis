"""Compare the locally reparameterized lid at the exact reported action."""
from pathlib import Path
import sys

import bpy

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.face26 import verify as visual
from BlackPrince.face26.profile import engine
from BlackPrince.face26r1.ranges import guide
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.face26r2.surface import ReconstructedSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.ues.anatomy import load_anatomy

out=ROOT/"staging/UES-2.6-R2/verification/lid-trial"
(out/"renders").mkdir(parents=True,exist_ok=True)
visual.OUT=out
ctx=bpy.context
rig=DETACH(ctx.scene)
skin=bpy.data.objects["body"]
for k in tuple(skin.data.shape_keys.key_blocks)[1:]:
    k.value=0.
motor=engine(load_anatomy())
shape=ReconstructedSurface(skin)
face,eye,_,_=guide("ocular",.50,1.)[-1]
assert motor.submit("test",face.compile(eye.compile(motor.kinematics.anatomy).objectives)).status=="accepted"
while motor.active:
    motor.tick(.04)
mirror(rig,motor)
bpy.data.objects["hair"].hide_render=True
for value,name in ((False,"rebuilt"),(True,"source")):
    shape.show_source_lid=value
    shape._last=None
    shape.update(motor)
    ctx.view_layer.update()
    visual.render(ctx,name,skin)
shape.close()
