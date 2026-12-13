"""Compare the R2 default with published UES-2.5 geometry at equal objectives."""
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.eye25.surface import OcularSurface
from BlackPrince.face26.profile import engine
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.face26r2.surface import ReconstructedSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json,sha
from BlackPrince.ues2.blender_surface import coordinates

ctx=bpy.context
anatomy=load_anatomy()
assert sha(bpy.data.filepath)==anatomy.source_sha256
rig=DETACH(ctx.scene)
skin=bpy.data.objects["body"]
for k in tuple(skin.data.shape_keys.key_blocks)[1:]:
    k.value=0.
m=engine(anatomy)
surface=ReconstructedSurface(skin)
assert surface.show_source_lid
done={}
for label,eye in (
    ("gaze-only",OcularMove(EyeGoal(7.,3.),EyeGoal(-5.,4.))),
    ("left-mid-closure",OcularMove(left=EyeGoal(2.,-3.,.68))),
    ("right-full-closure",OcularMove(right=EyeGoal(2.,-3.,1.))),
    ("bilateral",OcularMove(EyeGoal(4.,-2.,.80),EyeGoal(4.,-2.,.43)))):
    m.reset("verify")
    assert m.submit("verify",eye.compile(m.kinematics.anatomy)).status=="accepted"
    for _ in range(200):
        if not m.active:
            break
        m.tick(.035)
    assert m.feedback.status=="reached"
    mirror(rig,m)
    surface._last=None
    surface.update(m)
    ctx.view_layer.update()
    actual=coordinates(skin)
    surface.key.value=0.
    ocular=OcularSurface(skin)
    try:
        ocular.update(m)
        ctx.view_layer.update()
        error=float(np.max(np.abs(coordinates(skin)-actual)))
        assert error<2e-6,error
        done[label]=error
    finally:
        ocular.close()
surface.close()
atomic_json(ROOT/"staging/UES-2.6-R2/verification/ocular_regression.json",
            {"master_sha256":anatomy.source_sha256,"cases_max_coordinate_error_m":done})
print("UES26R2_OCULAR",done,flush=True)
