"""Inspect the source islands and reproduce the R1 eyelid failure in isolation."""
from pathlib import Path
import runpy
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.face26 import verify as image_tools
from BlackPrince.face26.profile import FaceMove,FaceSide,engine
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.face26r1.ranges import guide
from BlackPrince.face26r1.surface import CalibratedSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json,read,sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.6-R2/verification"
IMAGE=OUT/"r1-isolation"
IMAGE.mkdir(exist_ok=True)
(IMAGE/"renders").mkdir(exist_ok=True)
image_tools.OUT=IMAGE
DONORS=("びっくり眉L","びっくり眉R","怒り眉L","怒り眉R","困り眉L","困り眉R",
        "blink","vrc.v_blink","ウインク1L","ウインク1R","ウインク2L","ウインク2R","smile")


def arrays(skin):
    return {k.name:np.array([tuple(p.co) for p in k.data],dtype=np.float64)
            for k in skin.data.shape_keys.key_blocks if k.name in (*DONORS,"Basis")}


def components(skin):
    parent=list(range(len(skin.data.vertices)))
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i
    for edge in skin.data.edges:
        a,b=(root(i) for i in edge.vertices)
        parent[b]=a
    groups={}
    for i in range(len(parent)):
        groups.setdefault(root(i),[]).append(i)
    return list(groups.values())


def settle(motor,move):
    assert motor.submit("audit",move).status=="accepted"
    for _ in range(170):
        if not motor.active:
            break
        motor.tick(.04)
    assert motor.feedback.status=="reached"


def main():
    ctx=bpy.context
    model=load_anatomy()
    actual=sha(bpy.data.filepath)
    assert model.source_sha256==actual
    rig=runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="r2_detach")["detached"](ctx.scene)
    skin=bpy.data.objects["body"]
    hair=bpy.data.objects["hair"]
    for k in tuple(skin.data.shape_keys.key_blocks)[1:]:
        k.value=0.
    data=arrays(skin)
    basis=data.pop("Basis")
    groups=components(skin)
    brow_mask=np.zeros(len(basis),dtype=bool)
    for n,g in data.items():
        if "眉" in n:
            brow_mask|=np.linalg.norm(g-basis,axis=1)>.00015
    row=[]
    side_regions={}
    x,y,z=basis.T
    for sid,sgn in (("left",1.),("right",-1.)):
        u=x*sgn
        s=(u>0)
        side_regions[sid]={
          "brow":np.flatnonzero(s&brow_mask),
          "upper_orbit":np.flatnonzero((u>.013)&(u<.061)&(z>1.554)&(z<1.585)&(y<-.067)),
          "lower_orbit":np.flatnonzero((u>.014)&(u<.065)&(z>1.537)&(z<=1.554)&(y<-.060)),
          "cheek":np.flatnonzero((u>.025)&(u<.076)&(z>1.522)&(z<1.549)&(y<-.060))}
    for ids in groups:
        pts=basis[ids]
        center=pts.mean(axis=0)
        if not (center[2]>1.505 and center[1]<-.057 or np.any(brow_mask[ids])):
            continue
        mag={n:np.linalg.norm(g[ids]-pts,axis=1) for n,g in data.items()}
        row.append({"ids":ids,"size":len(ids),"centre":list(center),"bounds":[pts.min(axis=0).tolist(),pts.max(axis=0).tolist()],
                    "brow_donor_vertices":int(brow_mask[ids].sum()),
                    "donor_offsets":{n:{"above_point15_mm":int((m>.00015).sum()),
                        "peak_mm":float(1000.*m.max())} for n,m in mag.items()}})
    ocular_weights={}
    for side,g in (("left","eyeR_L"),("right","eyeR_R")):
        idx=skin.vertex_groups[g].index
        ocular_weights[side]=[v.index for v in skin.data.vertices if any(p.group==idx and p.weight>.8 for p in v.groups)]
    report={"master_sha256":actual,"islands":row,
            "regions":{s:{k:v.tolist() for k,v in q.items()} for s,q in side_regions.items()},
            "eyes":ocular_weights,"authored":{}}
    for name,g in data.items():
        delta=g-basis
        report["authored"][name]={s:{k:{"median_xyz_mm":list(np.median(delta[v],axis=0)*1000.),
               "peak_mm":float(1000.*np.linalg.norm(delta[v],axis=1).max(initial=0.))}
                      for k,v in q.items()} for s,q in side_regions.items()}
    motor=engine(model)
    anatomy=motor.kinematics.anatomy
    shape=CalibratedSurface(skin)

    def apply():
        mirror(rig,motor)
        shape.update(motor)
        ctx.view_layer.update()

    apply()
    neutral=coordinates(skin)
    probe=image_tools.MeshProbe(skin,neutral,shape)
    patches={}
    for side,q in side_regions.items():
        for name,indices in q.items():
            faces=shape.faces[np.isin(shape.faces,indices).all(axis=1)]
            if not len(faces):
                continue
            area=image_tools.area(neutral,faces)
            patches[side,name]=(faces,area,area>1e-8)

    def metrics(xyz):
        result=probe.read(xyz)
        result["regional"]={}
        for (side,name),(faces,ref,ok) in patches.items():
            if not ok.any():
                continue
            area=image_tools.area(xyz,faces)
            idx=side_regions[side][name]
            d=xyz[idx]-neutral[idx]
            result["regional"][f"{side}.{name}"]={"p05_area_ratio":float(np.percentile(area[ok]/ref[ok],5)),
                   "median_xyz_mm":(1000.*np.median(d,axis=0)).tolist(),
                   "median_distance_mm":float(1000.*np.median(np.linalg.norm(d,axis=1)))}
        return result

    def capture(label):
        hair.hide_render=True
        image_tools.render(ctx,label,skin)
        return metrics(coordinates(skin))

    result={"neutral":capture("source-neutral")}
    face,eye,_,_=guide("ocular",.50,1.)[-1]
    gaze=OcularMove(EyeGoal(5.,0.),EyeGoal(5.,0.))
    closures=OcularMove(EyeGoal(closure=.68),EyeGoal(closure=.28))
    zero=FaceSide()
    # Same nominal closure on each side is a diagnostic mirror, not a reduced target.
    mirror_closures=OcularMove(EyeGoal(closure=.68),EyeGoal(closure=.68))
    for label,move,ocular,corrective in (
        ("eyes-only",FaceMove(zero,zero),gaze,True),
        ("r1-lids-only",FaceMove(zero,zero),closures,True),
        ("r1-lids-mirrored",FaceMove(zero,zero),mirror_closures,True),
        ("r1-cheek-only",FaceMove(FaceSide(cheek_raise=.92),zero),None,True),
        ("r1-periocular-only",FaceMove(FaceSide(orbital_tighten=.70),zero),None,True),
        ("r1-brow-only",FaceMove(FaceSide(inner_raise=.85),zero),None,True),
        ("r1-corrective-only",FaceMove(zero,zero),None,True),
        ("r1-combined-off",face,eye,False),
        ("r1-combined-on",face,eye,True)):
        motor.reset("audit")
        shape.corrective=corrective
        apply()
        settle(motor,move.compile(ocular.compile(anatomy).objectives if ocular else ()))
        apply()
        result[label]=capture(label)
    shape.close()
    motor.reset("audit")
    mirror(rig,motor)
    # Compare the intact native donor on the same basis and lighting.
    skin.data.shape_keys.key_blocks["ウインク1L"].value=.68
    ctx.view_layer.update()
    result["source-authored-left-wink"]=capture("source-authored-left-wink")
    skin.data.shape_keys.key_blocks["ウインク1L"].value=0.
    shape=FacialSurface(skin)
    settle(motor,face.compile(eye.compile(anatomy).objectives))
    apply()
    result["ues26-combined"]=capture("ues26-combined")
    # Eye- and lid-only regression is the exact shared UES-2.5 adapter output.
    motor.reset("audit")
    apply()
    settle(motor,closures.compile(anatomy))
    apply()
    result["ues25-equivalent-lid-adapter"]=capture("ues25-equivalent-lid-adapter")
    shape.close()
    report["isolation"]=result
    owner=ROOT/"staging/UES-2.6-R1/owner"
    report["r1_saved_owner_verdict_paths"]=[str(p.relative_to(ROOT)) for p in owner.glob("ues26r1-*.json")]
    report["reported_owner_rejection"]="Weak brow/cheek actions and abnormal left orbital surface in held combined pose"
    report["r1_publication_sha256"]=sha(ROOT/"staging/UES-2.6-R1/publication.json")
    atomic_json(OUT/"audit.json",report)
    print("UES26R2 inspection",[(v["size"],v["brow_donor_vertices"]) for v in row if v["brow_donor_vertices"]],
          "source islands",len(groups),flush=True)


if __name__=="__main__":
    main()
