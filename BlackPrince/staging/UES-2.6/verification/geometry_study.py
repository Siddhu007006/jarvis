"""Measure cheek contour displacement and attribute orbital overlap by input."""
from pathlib import Path
import runpy
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import EyeGoal, OcularMove
from BlackPrince.face26.profile import FaceMove, FaceSide, engine
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.face26.verify import MeshProbe
from BlackPrince.hand23.surface import mirror
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates

ctx=bpy.context
model=load_anatomy()
actual=sha(bpy.data.filepath)
assert actual==model.source_sha256
rig=runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="study_detach")["detached"](ctx.scene)
skin=bpy.data.objects["body"]
for k in list(skin.data.shape_keys.key_blocks)[1:]:
    k.value=0.
motor=engine(model)
chart=motor.kinematics.anatomy
face=FacialSurface(skin)
mirror(rig,motor)
face.update(motor)
ctx.view_layer.update()
neutral=coordinates(skin)
probe=MeshProbe(skin,neutral,face)
x,y,z=neutral.T
mask=(abs(x)>.020)&(abs(x)<.065)&(z>1.520)&(z<1.548)&(y<-.064)
faces=face.faces[mask[face.faces].all(axis=1)]
plane=neutral[faces][:,:,(0,2)]
u,v=(plane[:,i]-plane[:,0] for i in (1,2))
area=.5*np.abs(u[:,0]*v[:,1]-u[:,1]*v[:,0])

def measure(move):
    motor.reset("study")
    assert motor.submit("study",move).status=="accepted"
    for _ in range(160):
        if not motor.active:
            break
        motor.tick(1/30)
    assert motor.feedback.status=="reached"
    mirror(rig,motor)
    face.update(motor)
    ctx.view_layer.update()
    xyz=coordinates(skin)
    result=probe.read(xyz)
    depth=(neutral[faces,1]-xyz[faces,1]).mean(axis=1)
    result["projected_cheek_displacement_integral_mm3"]=float(1e9*np.dot(depth,area))
    return result

combo=FaceMove(FaceSide(cheek_raise=1.,orbital_tighten=.85,inner_raise=.70,nose_wrinkle=.55),
               FaceSide(cheek_compress=.75,brow_draw=.75,outer_raise=.6))
eye=OcularMove(EyeGoal(4.,-3.,.70),EyeGoal(4.,-3.,.25))
out={"master_sha256":actual,"projected_cheek_triangles":len(faces),
     "method":"Signed depth displacement integrated over bind XZ triangle area, not closed tissue volume",
     "cases":{"eye_only":measure(eye.compile(chart)),"face_only":measure(combo.compile()),
              "face_and_eyes":measure(combo.compile(eye.compile(chart).objectives))}}
for field in ("cheek_raise","cheek_compress","cheek_lateral"):
    side=FaceSide(**{field:1.})
    out["cases"][field]=measure(FaceMove(side,side).compile())
face.close()
atomic_json(Path(__file__).with_name("geometry_study.json"),out)
print("UES26_STUDY",len(faces),{k:(r["eye_rim_overlap_candidates"],
      round(r["projected_cheek_displacement_integral_mm3"],2)) for k,r in out["cases"].items()},flush=True)
