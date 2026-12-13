"""Controlled study of actual mesh contact versus fixed-radius proxy clearance."""
from pathlib import Path
import runpy
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.hand23.contact import RADII, fit, set_digit
from BlackPrince.hand23.profile import FINGER_LIMITS,THUMB_LIMITS,HandGoal,HandMove,curl,engine
from BlackPrince.hand23.surface import PalmCorrective,mirror
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json
from BlackPrince.ues2.blender_surface import coordinates

VR=runpy.run_path(str(ROOT/"hand23/verify.py"),run_name="clearance_helpers")


def study():
    model=load_anatomy()
    bpy.ops.wm.open_mainfile(filepath=str(VR["MASTER"]),use_scripts=False)
    ctx=bpy.context
    rig=VR["DETACH"](ctx.scene)
    parent=bpy.data.objects["body"]
    for obj in ctx.scene.objects:
        if obj.type=="MESH" and obj.data.shape_keys:
            for k in tuple(obj.data.shape_keys.key_blocks)[1:]:
                k.value=0.
    ctx.view_layer.update()
    m=engine(model)
    anatomy=m.kinematics.anatomy
    baseline=coordinates(parent)
    shape=PalmCorrective(parent,rig,anatomy)
    report=[]
    for side,h in anatomy.hands.items():
        mesh=VR["MeshReview"](parent,h,baseline)
        for digit in ("index","little"):
            for condition,preshape in (("open",.15),("curled",.60)):
                goal=HandGoal(palm=(15.,6.),fingers=curl(preshape))
                for r,p,z in ((.66,.75,0.),(.85,.50,0.),(.15,.40,-.90)):
                    for mm in (.45,2.5,4.5):
                        n=np.array(h.radial)*r+np.array(h.palmar)*p+np.array(h.axis)*z
                        offset=n/np.linalg.norm(n)*(RADII["thumb"]+RADII[digit]+mm/1000.)
                        def pose(a):
                            return set_digit(set_digit(goal,"thumb",a[:5]),digit,a[5:])
                        def residual(a):
                            value=pose(a)
                            return np.array(h.tip("thumb",value))-h.tip(digit,value)-offset
                        limits=(*THUMB_LIMITS,*FINGER_LIMITS)
                        x,error=min((fit(residual,seed,limits,budget=31) for seed in (
                             (40.,43.,23.,28.,12.,59.,65.,29.,-5.),
                             (49.,-9.,51.,35.,49.,44.,85.,40.,-10.))),key=lambda pair:pair[1])
                        a=pose(x)
                        result=m.submit("study",HandMove(**{side:a},speed=.50).compile(m))
                        assert result.status=="accepted"
                        while m.active:
                            result=m.tick(.05)
                        assert result.status=="reached"
                        mirror(rig,m)
                        shape.update(ctx,m)
                        observed=mesh.measure(coordinates(parent))
                        report.append({"side":side,"digit":digit,"preshape":condition,
                              "direction":[r,p,z],"margin_mm":mm,"proxy_target_error_m":error,
                              "distinct_mesh_pair_counts":observed["cross_digit_bvh_pairs"],
                              "pad_gap_m":observed["distal_pad_min_vertex_gaps_m"][digit],
                              "goal_deg":a.wire()})
    shape.close()
    atomic_json(VR["OUT"]/"clearance_study.json",{"cases":report,"model_sha256":model.source_sha256})
    print("UES23_CLEARANCE_STUDY",len(report),flush=True)


if __name__=="__main__":
    study()
