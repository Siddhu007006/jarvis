"""Measure actual skin cross-section roll and radius along the forearm."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np

s=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(s/"movement_lab"))
from black_prince_movement_lab.distal import DistalController
from black_prince_movement_lab.distal_lab import STANCE
from black_prince_movement_lab.motor_contract import Command
from black_prince_movement_lab.motion import get_motion,readco

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
m.apply(STANCE)
ctrl=DistalController(m)


def slices(side,elbow,twist):
    ctrl.execute(Command(joints={side:{"elbow":elbow,"twist":twist,"wrist":0,"dev":0}}))
    patch=ctrl.surfaces[side]
    limb=patch.limb
    eval=readco(m.body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)[patch.ids]
    undo=(limb.lower.matrix@limb.lower.bone.matrix_local.inverted()).inverted()
    skin=eval@np.asarray(undo.to_3x3()).T+np.array(undo.translation)
    rel=skin-patch.origin
    axial=rel@patch.axis
    radial=rel-axial[:,None]*patch.axis
    angle=np.arctan2(np.cross(patch.radial,radial)@patch.axis,np.einsum("vi,vi->v",patch.radial,radial))
    result={}
    raw=np.linalg.norm(patch.radial,axis=1)
    length=limb.length
    for name,a,b in (("proximal",.12,.35),("mid",.40,.66),("distal",.95,1.01)):
        keep=(patch.s>=a*length)&(patch.s<=b*length)&(raw>.008)
        assert int(keep.sum())>=5,(name,int(keep.sum()),np.histogram(patch.s/length,bins=np.linspace(0,1,21))[0].tolist())
        rot=np.angle(np.mean(np.exp(1j*angle[keep])))
        ratio=np.linalg.norm(radial[keep],axis=1)/raw[keep]
        result[name]={"angle_radians":float(rot),"median_radius_ratio":float(np.median(ratio)),
                      "fifth_percentile_radius_ratio":float(np.quantile(ratio,.05)),"sample_vertices":int(keep.sum())}
    return result


report=[]
for side in ("L","R"):
    for elbow in (25,70,110):
        base=slices(side,elbow,0.)
        for angle in (-75,-37,37,75):
            rings=slices(side,elbow,angle)
            roll=[]
            for name,point in rings.items():
                difference=np.angle(np.exp(1j*(point["angle_radians"]-base[name]["angle_radians"])))
                point["clinical_delta_deg"]=float(np.degrees(difference)*ctrl.limbs[side].pron_sign)
                roll.append((1 if angle>0 else -1)*point["clinical_delta_deg"])
            ok=0.<roll[0]<roll[1]<roll[2]
            report.append({"side":side,"elbow":elbow,"command_deg":angle,"profile_monotonic":ok,"rings":rings})
            print("M1B_PROFILE",side,elbow,angle,[round(r,2) for r in roll],ok,flush=True)
(s/"verification"/"twist_profile.json").write_text(json.dumps({"specimen":"evaluated skin vertices","cases":report,
      "monotonic_checks":sum(row["profile_monotonic"] for row in report)},indent=2),encoding="utf-8")
assert all(row["profile_monotonic"] for row in report),"One or more skin roll profiles failed"
