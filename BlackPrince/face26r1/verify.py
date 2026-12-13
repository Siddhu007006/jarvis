"""Measure both sides at three intensities on an independently reopened Master."""
from pathlib import Path
from random import Random
from time import perf_counter
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))

from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.face26 import verify as base_verify
from BlackPrince.face26.profile import FaceMove,FaceSide,LABELS,SIDES,engine
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.face26r1.ranges import LEVELS,MAXIMA_MM
from BlackPrince.face26r1.surface import CalibratedSurface
from BlackPrince.face26r1.surface_study import DETACH,capture,collect,lower_diff,scene_setup
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import MASTER,SOURCES,atomic_json,sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.6-R1/verification"


def run():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCES[MASTER]),load_ui=False)
    body=load_anatomy()
    source=sha(bpy.data.filepath)
    assert source==body.source_sha256
    ctx=bpy.context
    rig=DETACH(ctx.scene)
    skin=bpy.data.objects["body"]
    for key in tuple(skin.data.shape_keys.key_blocks)[1:]:
        key.value=0.
    motor=engine(body)
    model=motor.kinematics.anatomy
    times=[]
    shape=FacialSurface(skin)
    base_verify.OUT=OUT
    (OUT/"renders").mkdir(exist_ok=True)

    def apply():
        mirror(rig,motor)
        shape.update(motor)
        ctx.view_layer.update()

    def step(move,extras=(),performance=False):
        result=motor.submit("verify",move.compile(extras))
        assert result.status=="accepted",result
        progress=[]
        for _ in range(220):
            if not motor.active:
                break
            start=perf_counter()
            result=motor.tick(1/30)
            apply()
            duration=1000.*(perf_counter()-start)
            if performance:
                times.append(duration)
            progress.append(shape.applied_max_mm)
        assert result.status=="reached",result
        return progress

    apply()
    neutral=coordinates(skin)
    original=collect(ctx)
    probe=base_verify.MeshProbe(skin,neutral,shape)
    neutral_stats=probe.read(neutral)
    old={}
    for side in SIDES:
        for field in LABELS:
            step(FaceMove(**{s:FaceSide(**{field:1.}) if s==side else FaceSide() for s in SIDES}))
            xyz=coordinates(skin)
            old[side,field]={"local_mm":shape.applied_max_mm,"surface":probe.read(xyz)}
    motor.reset("verify")
    apply()
    shape.close()

    shape=CalibratedSurface(skin)
    exhaustive={}
    base_verify.render(ctx,"neutral",skin)
    for side in SIDES:
        for name in LABELS:
            motor.reset("verify")
            apply()
            values=[]
            for level in LEVELS:
                move=FaceMove(**{s:FaceSide(**{name:level}) if s==side else FaceSide() for s in SIDES})
                progression=step(move,performance=True)
                raw,effective=model.facial_channels(motor.state)
                actual=raw[side][name]
                assert abs(actual-level)<1e-7 and abs(effective[side][name]-level)<1e-7
                xyz=coordinates(skin)
                delta=np.linalg.norm(xyz-neutral,axis=1)
                evaluated=float(1000.*delta.max())
                assert abs(evaluated-shape.applied_max_mm)<.015,(side,name,evaluated,shape.applied_max_mm)
                assert shape.per_side_mm["right" if side=="left" else "left"]<1e-6
                assert float(np.max(delta[probe.mouth]))<=2e-6
                evidence=probe.read(xyz)
                assert evidence["patch_area_ratio_p05"]>.82,(side,name,level,evidence)
                assert len(progression)>=4 and evaluated>.22
                values.append({"requested":level,"motor_achieved":actual,"resolved":effective[side][name],
                               "local_mm":shape.applied_max_mm,"evaluated_mm":evaluated,
                               "surface":evidence,"guard_scale":shape.scale})
            assert values[0]["evaluated_mm"]<values[1]["evaluated_mm"]<values[2]["evaluated_mm"]
            assert values[-1]["evaluated_mm"]>old[side,name]["local_mm"],(side,name,values[-1],old[side,name])
            if side=="left" and name in ("inner_raise","brow_lower","cheek_raise","orbital_tighten","nose_wrinkle"):
                base_verify.render(ctx,f"{name}-peak",skin)
            exhaustive[f"{side}.{name}"]={"local_target_mm":MAXIMA_MM[name],"previous_max":old[side,name],
                                      "levels":values}
            print("UES26R1_RANGE",side,name,round(old[side,name]["local_mm"],3),
                  round(values[-1]["evaluated_mm"],3),values[-1]["surface"]["eye_rim_overlap_candidates"],
                  flush=True)

    combos={}
    rng=Random(261053)
    for i in range(5):
        motor.reset("verify")
        apply()
        rows=[FaceSide(**{n:rng.uniform(.15,.96) for n in LABELS}) for _ in SIDES]
        step(FaceMove(*rows),performance=True)
        xyz=coordinates(skin)
        combos[f"unseen-{i}"]={"local_mm":shape.applied_max_mm,"surface":probe.read(xyz),
                               "guard_scale":shape.scale}

    motor.reset("verify")
    apply()
    left=FaceSide(inner_raise=.95,cheek_raise=.93,orbital_tighten=.70)
    right=FaceSide(outer_raise=.90,brow_draw=.8,cheek_compress=.82,nose_wrinkle=.60)
    eye=OcularMove(EyeGoal(5.,-2.,.68),EyeGoal(5.,-2.,.28))
    step(FaceMove(left,right),eye.compile(model).objectives,performance=True)
    on=coordinates(skin)
    model_state=motor.state
    combo={"local_mm":shape.applied_max_mm,"guard_scale":shape.scale,"surface":probe.read(on)}
    base_verify.render(ctx,"eyes-lids-face-peak",skin)
    shape.preview(True)
    apply()
    preview=coordinates(skin)
    assert motor.state is model_state and float(np.linalg.norm(preview-on,axis=1).max())>.001
    assert np.max(np.abs(preview[probe.mouth]-on[probe.mouth]))<2e-6
    combo["same_pose_neutral_face_delta_mm"]=float(1000.*np.linalg.norm(preview-on,axis=1).max())
    combo["eyes_and_lids_only"]=probe.read(preview)
    base_verify.render(ctx,"eyes-lids-neutral-face",skin)
    shape.preview(False)
    apply()
    assert float(np.abs(on-coordinates(skin)).max())<2e-6
    shape.corrective=False
    apply()
    combo["corrective_disabled"]=probe.read(coordinates(skin))
    shape.corrective=True
    apply()
    combos["eyes_lids_face"]=combo
    lower=lower_diff(original,collect(ctx))
    assert all(row["peak_delta_mm"]==0. for row in lower.values())
    camera=scene_setup(ctx)
    capture(ctx,camera,"ues26-r1-articulated","solid")
    capture(ctx,camera,"ues26-r1-articulated","material")
    ctx.scene.camera=None

    motor.reset("verify")
    apply()
    head=CervicalMove((4.,-5.,2.),(5.,13.,3.))
    step(FaceMove(left,right),head.compile().objectives,performance=True)
    combos["head_face"]={"local_mm":shape.applied_max_mm,"surface":probe.read(coordinates(skin)),
                         "guard_scale":shape.scale}
    base_verify.render(ctx,"combined-head-face-peak",skin)
    motor.reset("verify")
    apply()
    reset=float(np.abs(coordinates(skin)-neutral).max())
    assert reset<2e-6
    assert len(exhaustive)==18 and len(times)>600
    atomic_json(OUT/"range.json",{"schema":"mk37.ues2.facial_range_verification/1",
         "master_sha256":source,"articulation":"PASS","neutral":neutral_stats,
         "neutral_max_error_m":reset,"cases":exhaustive,"combined":combos,"under_neck_and_chest_max_delta":lower,
         "timing_ms":{"samples":len(times),"median":float(np.median(times)),"p95":float(np.percentile(times,95)),
                      "max":max(times)}})
    shape.close()


if __name__=="__main__":
    run()
