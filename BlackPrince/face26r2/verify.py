"""Measure and render the same brow, cheek and eyelid landmarks across poses."""
from pathlib import Path
from random import Random
import sys
from time import perf_counter

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.face26 import verify as visual
from BlackPrince.face26.profile import FaceMove,FaceSide,LABELS,SIDES,engine
from BlackPrince.face26r1.ranges import guide
from BlackPrince.face26r1.surface import CalibratedSurface
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.face26r2.surface import BROWS,CHEEKS,DIRECTIONS,ReconstructedSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import MASTER,SOURCES,atomic_json,read,sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.6-R2/verification"
LEVELS=(.25,.50,.75,1.)
ZERO=FaceSide()


def ratios(reference,xyz,faces):
    a,b,c=reference[faces].transpose(1,0,2)
    u,v,w=xyz[faces].transpose(1,0,2)
    before=np.cross(b-a,c-a)
    after=np.cross(v-u,w-u)
    norm=np.linalg.norm(before,axis=1)
    valid=norm>2e-8
    area=np.linalg.norm(after[valid],axis=1)/norm[valid]
    signed=np.einsum("ij,ij->i",before[valid],after[valid])/(norm[valid]**2)
    return {"samples":int(valid.sum()),"area_ratio_p05":float(np.percentile(area,5)),
            "area_ratio_p95":float(np.percentile(area,95)),
            "reversed_bind_normal_count":int((signed<0).sum())}


def movement(reference,xyz,ids,axis,sign):
    delta=(xyz[ids]-reference[ids])*1000.
    direction=delta[:,axis]*sign
    return {"vertex_count":len(ids),"median_xyz_mm":np.median(delta,axis=0).tolist(),
            "median_direction_mm":float(np.median(direction)),
            "p10_direction_mm":float(np.percentile(direction,10)),
            "p90_direction_mm":float(np.percentile(direction,90)),
            "above_1_mm_fraction":float(np.mean(direction>1.))}


def main():
    bpy.ops.wm.open_mainfile(filepath=str(SOURCES[MASTER]),load_ui=False)
    ctx=bpy.context
    source=sha(bpy.data.filepath)
    definition=load_anatomy()
    assert source==definition.source_sha256
    rig=DETACH(ctx.scene)
    skin=bpy.data.objects["body"]
    hair=bpy.data.objects["hair"]
    for k in tuple(skin.data.shape_keys.key_blocks)[1:]:
        k.value=0.
    motor=engine(definition)
    model=motor.kinematics.anatomy
    audit=read(OUT/"audit.json")
    shape=CalibratedSurface(skin)
    faces=triangles(skin)
    timed=[]
    visual.OUT=OUT
    (OUT/"renders").mkdir(exist_ok=True)

    def apply():
        mirror(rig,motor)
        shape.update(motor)
        ctx.view_layer.update()

    def run(move,eye=None,head=None,*,record=False,reset=False):
        if reset:
            motor.reset("verify")
            apply()
        extras=() if head is None else head.compile().objectives
        if eye is not None:
            extras=eye.compile(model,extras).objectives
        result=motor.submit("verify",move.compile(extras))
        assert result.status=="accepted",result
        for _ in range(200):
            if not motor.active:
                break
            start=perf_counter()
            result=motor.tick(1/30)
            apply()
            if record:
                timed.append(1000.*(perf_counter()-start))
        assert result.status=="reached",result
        return coordinates(skin)

    apply()
    neutral=coordinates(skin)
    ids={}
    patches={}
    for side,q in audit["regions"].items():
        ids[side]={"brow":np.asarray(q["brow"]),
                   "cheek":np.asarray(sorted(set(q["cheek"])-set(audit["eyes"][side])))}
        for rim in ("upper_orbit","lower_orbit"):
            patches[side,rim]=faces[np.isin(faces,q[rim]).all(axis=1)]

    def landmarks(side,name,xyz):
        sign=1 if side=="left" else -1
        axis,direction=DIRECTIONS.get(name,(2,1))
        group=ids[side]["brow" if name in BROWS else "cheek"]
        args=axis,direction*(sign if axis==0 else 1)
        result=movement(neutral,xyz,group,*args)
        if name in ("inner_raise","outer_raise"):
            ordered=group[np.argsort(sign*neutral[group,0])]
            result["medial"]=movement(neutral,xyz,ordered[:16],*args)
            result["lateral"]=movement(neutral,xyz,ordered[-16:],*args)
        return result

    def goal(side,name,level):
        return FaceMove(**{s:FaceSide(**{name:level}) if s==side else ZERO for s in SIDES})

    baseline={}
    for side in SIDES:
        for label in (*BROWS,*CHEEKS):
            xyz=run(goal(side,label,1.),reset=True)
            baseline[side,label]=landmarks(side,label,xyz)
    motor.reset("verify")
    apply()
    shape.close()
    shape=ReconstructedSurface(skin)
    shape.show_source_lid=False
    apply()
    probe=visual.MeshProbe(skin,neutral,shape)

    def observations(xyz):
        result=probe.read(xyz)
        result["orbit"]={f"{s}.{r}":ratios(neutral,xyz,f) for (s,r),f in patches.items()}
        return result

    def capture(name,visible=False):
        hair.hide_render=not visible
        visual.render(ctx,name,skin)

    cases={}
    capture("neutral")
    capture("neutral-hair",True)
    for side in SIDES:
        for label in LABELS:
            motor.reset("verify")
            apply()
            values=[]
            for f in LEVELS:
                xyz=run(goal(side,label,f),record=True)
                req,mixed=model.facial_channels(motor.state)
                assert abs(req[side][label]-f)<1e-7 and abs(mixed[side][label]-f)<1e-7
                assert shape.per_side_mm["right" if side=="left" else "left"]<1e-6
                data=observations(xyz)
                assert data["mouth_peak_delta_mm"]<.002
                values.append({"intensity":f,"achieved":req[side][label],"peak_mm":shape.applied_max_mm,
                               "landmarks":landmarks(side,label,xyz),"surface":data,"scale":shape.scale})
                capture(f"{side}-{label}-{int(100*f):03}")
            if label in BROWS:
                capture(f"{side}-{label}-100-hair",True)
            ref=baseline.get((side,label))
            end=values[-1]["landmarks"]
            if ref:
                wing="medial" if label=="inner_raise" else "lateral" if label=="outer_raise" else None
                a,b=(end[wing],ref[wing]) if wing else (end,ref)
                assert a["median_direction_mm"]>b["median_direction_mm"]+.5,(side,label,a,b)
                assert a["median_direction_mm"]>2.,(side,label,a)
            cases[f"{side}.{label}"]={"levels":values,"r1_landmarks":ref}
            print("UES26R2_RANGE",side,label,round(end["median_direction_mm"],2),flush=True)
        motor.reset("verify")
        apply()
        lid=[]
        for f in LEVELS:
            eye=OcularMove(**{s:EyeGoal(closure=f) if s==side else EyeGoal() for s in SIDES})
            xyz=run(FaceMove(ZERO,ZERO),eye,record=True)
            capture(f"{side}-lid-{int(100*f):03}")
            lid.append({"intensity":f,"surface":observations(xyz)})
        cases[f"{side}.lid"]={"levels":lid}

    combined={}
    facial,eye,_,_=guide("ocular",.50,1.)[-1]
    for name,face,goal_eye,corrective in (
        ("eyeball-only",FaceMove(ZERO,ZERO),OcularMove(EyeGoal(5.,0.),EyeGoal(5.,0.)),True),
        ("lid-only",FaceMove(ZERO,ZERO),OcularMove(EyeGoal(closure=.68),EyeGoal(closure=.28)),True),
        ("lid-mirrored",FaceMove(ZERO,ZERO),OcularMove(EyeGoal(closure=.68),EyeGoal(closure=.68)),True),
        ("cheek-only",FaceMove(FaceSide(cheek_raise=.92),ZERO),None,True),
        ("periocular-only",FaceMove(FaceSide(orbital_tighten=.70),ZERO),None,True),
        ("brow-only",FaceMove(FaceSide(inner_raise=.85),ZERO),None,True),
        ("corrective-only",FaceMove(ZERO,ZERO),None,True),
        ("combined-off",facial,eye,False),
        ("combined-on",facial,eye,True)):
        shape.corrective=corrective
        xyz=run(face,goal_eye,record=True,reset=True)
        combined[name]=observations(xyz)
        capture("r2-"+name)
        if name=="combined-on":
            held=motor.state
            shape.show_source_lid=True
            shape._last=None
            apply()
            combined["same-pose-original-lid-path"]=observations(coordinates(skin))
            capture("r2-same-pose-original-lid-path")
            shape.show_source_lid=False
            shape._last=None
            apply()
            assert motor.state is held and np.max(abs(xyz-coordinates(skin)))<2e-6
            capture("r2-combined-on-hair",True)
    rng=Random(2621403)
    for i in range(5):
        face=FaceMove(*(FaceSide(**{n:rng.uniform(0.,.85) for n in LABELS}) for _ in SIDES))
        xyz=run(face,record=True,reset=True)
        combined[f"unseen-{i}"]=observations(xyz)
    xyz=run(facial,head=CervicalMove((4.,-5.,2.),(5.,13.,3.)),record=True,reset=True)
    combined["face-head"]=observations(xyz)
    capture("r2-face-head",True)
    motor.reset("verify")
    apply()
    reset=float(np.max(np.abs(coordinates(skin)-neutral)))
    assert reset==0.,reset
    atomic_json(OUT/"reconstruction.json",{"schema":"mk37.ues2.face_reconstruction/1","articulation":"PASS",
        "lid_disposition":"FOLD PERSISTS; INHERITED PATH DEFAULT; REBUILD COMPARISON ONLY",
        "master_sha256":source,"levels":[0.,*LEVELS],"neutral_max_error_m":reset,
        "lid_vertices_rebuilt":{s:len(p) for s,p in shape.lid_support.items()},
        "cases":cases,"combined":combined,"timing_ms":{"samples":len(timed),
          "median":float(np.median(timed)),"p95":float(np.percentile(timed,95.)),"max":max(timed)}})
    shape.close()


if __name__=="__main__":
    main()
