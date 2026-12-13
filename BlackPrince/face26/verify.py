"""Reopen the pinned Master and measure composed facial deformation."""
from pathlib import Path
from random import Random
import runpy
import sys
from time import perf_counter
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.arm22.profile import ArmMove, ElbowGoal
from BlackPrince.eye25.profile import EyeGoal, OcularMove
from BlackPrince.eye25.surface import OcularSurface
from BlackPrince.face26.profile import FaceMove, FaceSide, LABELS, engine
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.hand23.surface import mirror
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.6/verification"


def render(ctx,case,skin):
    scene=ctx.scene
    scene.render.engine="BLENDER_WORKBENCH"
    shade=scene.display.shading
    shade.light="STUDIO"
    shade.color_type="TEXTURE"
    shade.show_cavity=False
    for o in scene.objects:
        if o.type=="MESH" and o.name not in ("body","hair","cloth1"):
            o.hide_render=True
    for material in bpy.data.materials:
        if material.node_tree:
            image=next((n for n in material.node_tree.nodes if n.type=="TEX_IMAGE" and n.image),None)
            if image:
                material.node_tree.nodes.active=image
    scene.render.resolution_x,scene.render.resolution_y=504,442
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    if scene.camera is None or scene.camera.name!="Facial evidence":
        camera=bpy.data.objects.new("Facial evidence",bpy.data.cameras.new("Facial evidence"))
        scene.collection.objects.link(camera)
        scene.camera=camera
        camera.data.type="ORTHO"
        camera.data.ortho_scale=.194
    center=Vector((0.,-.068,1.553))
    for view,direction in {"front":(0.,-1.,.0),"quarter":(.52,-1.,.06),"side":(1.,-.18,.05)}.items():
        scene.camera.location=center+Vector(direction)
        scene.camera.rotation_euler=(center-scene.camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath=str(OUT/"renders"/f"{case}-{view}.png")
        bpy.ops.render.render(write_still=True)


def area(xyz,faces):
    a,b,c=xyz[faces].transpose(1,0,2)
    return .5*np.linalg.norm(np.cross(b-a,c-a),axis=1)


class MeshProbe:
    def __init__(self,skin,neutral,face):
        self.neutral=neutral
        raw=triangles(skin)
        self.patch=face.faces
        self.bind_area=area(neutral,self.patch)
        self.valid=self.bind_area>1e-8
        x,y,z=neutral.T
        self.mouth=(abs(x)<.036)&(y<-.065)&(z<1.513)&(z>1.477)
        self.cheek=(abs(x)>.020)&(abs(x)<.065)&(y<-.064)&(z>1.520)&(z<1.548)
        region=(z>1.511)&(z<1.615)&(y<-.059)&(abs(x)<.080)
        eye_groups={g.index for g in skin.vertex_groups if g.name in {"eyeR_L","eyeR_R"}}
        eyes=np.array([any(g.group in eye_groups and g.weight>.95 for g in v.groups) for v in skin.data.vertices])
        self.eye_faces=raw[eyes[raw].all(axis=1)]
        self.local=raw[region[raw].all(axis=1)&~eyes[raw].any(axis=1)]
        xyz=np.rint(neutral*1e6).astype(int)
        _,alias=np.unique(xyz,return_inverse=True,axis=0)
        self.face_vertices=alias[self.local]

    def read(self,xyz):
        parts=xyz.tolist()
        surface=BVHTree.FromPolygons(parts,self.local.tolist(),all_triangles=True)
        eye=BVHTree.FromPolygons(parts,self.eye_faces.tolist(),all_triangles=True)
        own=sum(1 for a,b in surface.overlap(surface) if a<b
                and not np.any(self.face_vertices[a,:,None]==self.face_vertices[b,None,:]))
        ratios=area(xyz,self.patch)[self.valid]/self.bind_area[self.valid]
        delta=xyz-self.neutral
        return {"patch_area_ratio_p05":float(np.percentile(ratios,5)),
                "patch_area_ratio_p95":float(np.percentile(ratios,95)),
                "cheek_mean_depth_mm":float(1000.*delta[self.cheek,1].mean()),
                "mouth_peak_delta_mm":float(1000.*np.linalg.norm(delta[self.mouth],axis=1).max()),
                "eye_rim_overlap_candidates":len(surface.overlap(eye)),
                "non_adjacent_face_overlap_candidates":own}


def main():
    bpy.ops.wm.open_mainfile(filepath=str(ROOT/"BlackPrince_Master.blend"),load_ui=False)
    master=sha(bpy.data.filepath)
    model=load_anatomy()
    assert master==model.source_sha256
    ctx=bpy.context
    detach=runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="detach_face")["detached"]
    rig=detach(ctx.scene)
    skin=bpy.data.objects["body"]
    for k in list(skin.data.shape_keys.key_blocks)[1:]:
        k.value=0.
    motor=engine(model)
    chart=motor.kinematics.anatomy
    shape=FacialSurface(skin)

    def apply():
        mirror(rig,motor)
        shape.update(motor)
        ctx.view_layer.update()

    apply()
    neutral=coordinates(skin)
    probe=MeshProbe(skin,neutral,shape)
    neutral_stats=probe.read(neutral)
    # Compare the existing ocular renderer and the composed key at one
    # asymmetric lid-only endpoint from the same committed pose.
    silent=OcularMove(EyeGoal(3.,-2.,.63),EyeGoal(3.,-2.,.18))
    assert motor.submit("verify",silent.compile(chart)).status=="accepted"
    while motor.active:
        motor.tick(1/30)
    apply()
    composed=coordinates(skin)
    shape.key.value=0.
    ocular=OcularSurface(skin)
    try:
        ocular.update(motor)
        ctx.view_layer.update()
        ocular_parity=float(np.abs(coordinates(skin)-composed).max())
        assert ocular_parity<2e-6,ocular_parity
    finally:
        ocular.close()
    motor.reset("verify")
    apply()
    (OUT/"renders").mkdir(exist_ok=True)
    render(ctx,"neutral",skin)
    rows,times={},[]

    def run(name,move,extras=(),capture=False,comp=False):
        motor.reset("verify")
        apply()
        result=motor.submit("verify",move.compile(extras))
        assert result.status=="accepted",(name,result)
        peak=0.
        samples=0
        while motor.active and samples<160:
            start=perf_counter()
            result=motor.tick(1/30)
            apply()
            times.append(1000.*(perf_counter()-start))
            peak=max(peak,shape.applied_max_mm)
            samples+=1
        assert result.status=="reached" and peak>.22,(name,result,peak)
        xyz=coordinates(skin)
        stats=probe.read(xyz)
        if not extras:
            assert stats["mouth_peak_delta_mm"]<.002,(name,stats)
        record={"samples":samples,"max_applied_local_mm":peak,"corrective_scale":shape.scale,
                "surface":stats,"controls":chart.facial_feedback(motor.state)}
        if capture:
            render(ctx,name,skin)
        if comp:
            shape.corrective=False
            apply()
            raw=coordinates(skin)
            record["same_pose_unlimited"]=probe.read(raw)
            record["same_pose_difference_peak_mm"]=float(1000.*np.linalg.norm(raw-xyz,axis=1).max())
            render(ctx,name+"-no-corrective",skin)
            shape.corrective=True
            apply()
        rows[name]=record
        print("UES26",name,samples,round(peak,3),stats["eye_rim_overlap_candidates"],flush=True)

    for side in ("left","right"):
        for label in LABELS:
            run(side+"-"+label,FaceMove(**{side:FaceSide(**{label:1.})}),
                capture=side=="left" and label in ("inner_raise","cheek_raise","nose_wrinkle"))
    rng=Random(261733)
    for i in range(5):
        targets=tuple(FaceSide(**{k:rng.uniform(.03,.85) for k in LABELS}) for _ in range(2))
        run(f"unseen-{i}",FaceMove(*targets))
    face=FaceMove(FaceSide(cheek_raise=1.,orbital_tighten=.85,inner_raise=.70,nose_wrinkle=.55),
                  FaceSide(cheek_compress=.75,brow_draw=.75,outer_raise=.6))
    eye=OcularMove(left=EyeGoal(4.,-3.,.70),right=EyeGoal(4.,-3.,.25))
    run("ocular-composition",face,eye.compile(chart).objectives,capture=True,comp=True)
    neck=CervicalMove((5.,-4.,1.),(8.,9.,3.))
    # Existing arm compiler sees its original chart. Its output is committed
    # together with the other objectives by this scene's one facial motor.
    arm_chart=SimpleNamespace(kinematics=SimpleNamespace(anatomy=chart.ocular),active=motor.active)
    arm=ArmMove(left=ElbowGoal(40.,-12.),speed=.4).compile(arm_chart)
    run("head-arm-composition",face,neck.compile(arm.objectives).objectives,capture=True)
    motor.reset("verify")
    apply()
    reset=float(np.abs(coordinates(skin)-neutral).max())
    assert reset<2e-6,reset
    atomic_json(OUT/"facial.json",{"schema":"mk37.ues2.facial_verification/1","master_sha256":master,
        "articulation":"PASS","neutral":neutral_stats,"neutral_max_error_m":reset,
        "inherited_ocular_mesh_max_error_m":ocular_parity,"support":shape.support,
        "samples":len(times),"timing_ms":{"median":float(np.median(times)),"p95":float(np.percentile(times,95)),
                                        "max":max(times)},"cases":rows})
    shape.close()


if __name__=="__main__":
    main()
