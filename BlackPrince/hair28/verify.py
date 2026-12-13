"""Exercise the real weighted hair, the native adapter and the portable runtime."""
import ctypes
import os
from pathlib import Path
from dataclasses import replace
from statistics import median, quantiles
import sys
from time import perf_counter, process_time, sleep
from types import MappingProxyType

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.hair28.dynamics import OUT, REGIONS, Settings, engine
from BlackPrince.hair28.review_plan import GUIDES, Step, ZERO
from BlackPrince.hand23.surface import mirror
from BlackPrince.oral27.surface import OralSurface
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import PoseState
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates


def resources():
    if os.name!="nt":
        return {}
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_=[("size",wintypes.DWORD),("page_faults",wintypes.DWORD),
                  *((name,ctypes.c_size_t) for name in ("peak_ws","ws","peak_paged","paged",
                  "peak_nonpaged","nonpaged","pagefile","peak_pagefile","private"))]
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.GetCurrentProcess.restype=wintypes.HANDLE
    ps=ctypes.WinDLL("psapi",use_last_error=True)
    ps.GetProcessMemoryInfo.argtypes=(wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD)
    row=Counters()
    if not ps.GetProcessMemoryInfo(k.GetCurrentProcess(),ctypes.byref(row),ctypes.sizeof(row)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"working_set_mib":row.ws/2**20,"private_mib":row.private/2**20,
            "process_cpu_s":process_time()}


def visual(ctx,name,view):
    scene=ctx.scene
    scene.render.engine="BLENDER_WORKBENCH"
    shade=scene.display.shading
    shade.light="STUDIO"
    shade.color_type="TEXTURE"
    shade.show_cavity=False
    for obj in scene.objects:
        if obj.type=="MESH":
            obj.hide_render=obj.name not in ("body","hair","cloth1","metal")
    for material in bpy.data.materials:
        if material.node_tree:
            nodes=material.node_tree.nodes
            node=next((n for n in nodes if n.type=="TEX_IMAGE" and n.image),None)
            if node is not None:
                nodes.active=node
    scene.render.resolution_x,scene.render.resolution_y=500,500
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    if not scene.camera or scene.camera.name!="Hair diagnostic":
        scene.camera=bpy.data.objects.new("Hair diagnostic",bpy.data.cameras.new("Hair diagnostic"))
        scene.collection.objects.link(scene.camera)
        scene.camera.data.type="ORTHO"
        scene.camera.data.ortho_scale=.45
    center=Vector((0.,-.007,1.615))
    scene.camera.location=center+Vector(view)
    scene.camera.rotation_euler=(center-scene.camera.location).to_track_quat("-Z","Y").to_euler()
    scene.render.filepath=str(OUT/"renders"/f"{name}.png")
    bpy.ops.render.render(write_still=True)


def distribution(xs):
    return {"median":median(xs),"p95":quantiles(xs,n=100,method="inclusive")[94],"maximum":max(xs)}


def main():
    ctx=bpy.context
    anatomy=load_anatomy()
    assert sha(bpy.data.filepath)==anatomy.source_sha256
    rig=DETACH(ctx.scene)
    body=bpy.data.objects["body"]
    hair=bpy.data.objects["hair"]
    cloth=bpy.data.objects["cloth1"]
    surface=OralSurface(body)
    motor=engine(anatomy)
    model=motor.kinematics.anatomy
    views={"front":(0.,-1.,0.),"side":(1.,-.13,.08),"rear":(0.,1.,.03),"quarter":(.65,-1.,.08)}
    (OUT/"renders").mkdir(exist_ok=True)

    def apply(active=True):
        mirror(rig,motor.rig_frame() if active else motor)
        surface.update(motor)
        ctx.view_layer.update()

    def witness(active=True):
        apply(active)
        return coordinates(hair),coordinates(cloth)

    neutral=witness()
    assert all(np.array_equal(a,b) for a,b in zip(neutral,witness(False)))
    group_names={k:hair.vertex_groups.get(k).index for region,bones in REGIONS.items()
                 for k in bones if region!="ribbons"}
    section={key:np.array([v.index for v in hair.data.vertices if any(g.weight>.5
                        and g.group in {group_names[n] for n in names} for g in v.groups)],dtype=int)
             for key,names in REGIONS.items() if key!="ribbons"}
    ribbon_ids={g.index for g in cloth.vertex_groups if g.name.startswith("hairribbon")}
    ribbons=np.array([v.index for v in cloth.data.vertices if any(g.group in ribbon_ids and g.weight>.5
                     for g in v.groups)])
    all_hair_groups=frozenset(group_names.values())
    scalp=np.array([v.index for v in hair.data.vertices if not any(g.group in all_hair_groups and g.weight>0.
                    for g in v.groups)])
    hair.data.calc_loop_triangles()
    edges=np.array([tuple(edge.vertices) for edge in hair.data.edges],dtype=int)
    movable=np.unique(np.concatenate(list(section.values())))
    trees={}
    def tree(obj,coords):
        if obj not in trees:
            obj.data.calc_loop_triangles()
            faces=[tuple(f.vertices) for f in obj.data.loop_triangles]
            if obj==hair:
                ids=set(movable)
                faces=[f for f in faces if any(i in ids for i in f)]
            trees[obj]=faces
        return BVHTree.FromPolygons(coords.tolist(),trees[obj],all_triangles=True)

    def contacts(xyz):
        test=tree(hair,xyz)
        return {o.name:len(test.overlap(tree(o,coordinates(o)))) for o in (body,cloth)}

    def measure(on,off):
        displacement=1000.*np.linalg.norm(on[0]-off[0],axis=1)
        ribbon_mm=1000.*np.linalg.norm(on[1][ribbons]-off[1][ribbons],axis=1)
        a,b=edges.T
        ref=np.linalg.norm(off[0][a]-off[0][b],axis=1)
        length=np.linalg.norm(on[0][a]-on[0][b],axis=1)
        keep=ref>.00075
        return {**{r:float(displacement[ii].max()) for r,ii in section.items()},
                "ribbons":float(ribbon_mm.max()),"fixed_scalp_mm":float(displacement[scalp].max(initial=0.)),
                "edge_length_p95_ratio_delta":float(np.percentile(abs(length[keep]/ref[keep]-1.),95)),
                "edge_length_max_ratio_delta":float(np.max(abs(length[keep]/ref[keep]-1.)))}

    summaries={}
    timing=[]
    maximum_anchor=maximum_length=0.
    rng=np.random.default_rng(28019)
    base=Settings()
    samples=0
    work_before=resources()
    window=perf_counter()
    for case,guide in {**GUIDES,"unseen":(
            Step((4.9,-8.1,6.2),(-9.4,13.3,-5.5),(2.,-4.,2.8),hold=.8,combined=True),
            Step((-7.3,5.1,4.1),(10.,-7.,-5.4),(-3.,5.,1.6),hold=1.2),
            )}.items():
        motor.settings=base
        motor.reset("verify")
        peak=0.
        held=[]
        profile=[]
        proxy_contacts=0
        proxy_residual=0.
        peak_frame=None
        simulated=0.
        for step in guide:
            motor.settings=step.settings(base)
            result=motor.submit("verify",step.move(model,.36))
            assert result.status=="accepted",(case,result)
            elapsed=0.
            for i in range(270):
                dt=float(rng.uniform(.012,.029)) if case in ("unseen","reversal") else 1./30.
                simulated+=dt
                t=perf_counter()
                result=motor.tick(dt)
                apply()
                timing.append(1000.*(perf_counter()-t))
                samples+=1
                frame=motor.frame
                diff=float(max(frame.feedback["deflection_mm"].values()))
                proxy_contacts+=frame.feedback["proxy_contacts"]
                proxy_residual=max(proxy_residual,*frame.feedback["residual_proxy_mm"].values())
                maximum_anchor=max(maximum_anchor,max(float(np.linalg.norm(frame.body.pose.transforms[k].position_m-
                     np.asarray(motor.state.pose.transforms[k].position_m))) for k in model.hair_ids))
                maximum_length=max(maximum_length,float(np.max(abs(
                     np.linalg.norm(frame.points-frame.roots,axis=1)-motor.hair.length[:,0]))))
                if i%5==0:
                    profile.append({"time_s":round(simulated,3),"tip_deflection_mm":diff,
                                     "body_active":motor.active,"body_revision":motor.state.revision})
                if diff>peak:
                    on=(coordinates(hair),coordinates(cloth))
                    composite_face=coordinates(body)
                    on_contact=contacts(on[0])
                    off=witness(False)
                    assert np.array_equal(composite_face,coordinates(body)), (case,"body or facial geometry changed")
                    before_contact=contacts(off[0])
                    peak_frame={"mesh":measure(on,off),"triangle_candidates_on":on_contact,
                                "triangle_candidates_off":before_contact}
                    peak=diff
                    # Save the canonical frame and oral values for same-pose rendering.
                    peak_frame["frame"]=frame
                if not motor.active:
                    assert result.status=="reached",(case,result)
                    elapsed+=dt
                    if elapsed>=step.hold:
                        held.append(diff)
                        break
            else:
                raise AssertionError(f"Unbounded case {case}")
        assert peak_frame is not None and max(peak_frame["mesh"][r] for r in REGIONS)>.5,case
        assert peak_frame["mesh"]["fixed_scalp_mm"]<.001, (case,peak_frame["mesh"])
        # Restore the saved portable frame for matched renders with non-hair
        # transforms from the same committed body revision.
        best=peak_frame.pop("frame")
        if case in ("rapid","air","contact"):
            current=motor.frame
            motor.frame=best
            mirror(rig,motor.rig_frame())
            ctx.view_layer.update()
            for angle,view in views.items():
                visual(ctx,case+"-physics-"+angle,view)
            original=motor.frame
            reference=dict(original.body.pose.transforms)
            for key in model.hair_ids:
                segment=model.segments[key]
                reference[key]=reference[segment.parent].compose(segment.rest)
            motor.frame=replace(original,body=replace(original.body,pose=PoseState(MappingProxyType(reference))))
            mirror(rig,motor.rig_frame())
            ctx.view_layer.update()
            for angle,view in views.items():
                visual(ctx,case+"-rigid-"+angle,view)
            motor.frame=current
            apply()
        summaries[case]={"peak_endpoint_mm":peak,"held_endpoint_mm":held,"peak_frame":peak_frame,
                         "proxy_projection_attempts":proxy_contacts,"max_residual_proxy_mm":proxy_residual,
                         "time_series":profile}
        print("UES28_CASE",case,round(peak,2),peak_frame["mesh"],proxy_contacts,flush=True)

    assert maximum_anchor<1e-9 and maximum_length<2e-6
    matched={}
    # Use the same heading and excursion for the isolated speed comparison.
    # A contact-limited guide can saturate its cone regardless of speed.
    for name,rate in (("slow",.15),("rapid",.50)):
        motor.settings=Settings(collision=False)
        motor.reset("verify")
        move=Step((0.,5.,0.),(0.,21.,0.)).move(model,rate)
        assert motor.submit("verify",move).status=="accepted"
        peak=0.
        n=0
        while motor.active:
            motor.tick(.016)
            n+=1
            peak=max(peak,*motor.frame.feedback["deflection_mm"].values())
            assert n<200
        assert motor.feedback.status=="reached"
        matched[name]={"seconds":n*.016,"peak_endpoint_mm":peak,
                       "endpoint_mm_at_stop":max(motor.frame.feedback["deflection_mm"].values())}
    assert matched["rapid"]["peak_endpoint_mm"]>1.20*matched["slow"]["peak_endpoint_mm"]
    assert matched["rapid"]["endpoint_mm_at_stop"]>matched["slow"]["endpoint_mm_at_stop"]+1.
    assert summaries["settle"]["held_endpoint_mm"][-1]<.50
    motor.settings=base
    motor.reset("verify")
    assert all(np.array_equal(a,b) for a,b in zip(neutral,witness()))
    startup=resources()
    pure=[]
    start=perf_counter()
    for i in range(1600):
        t=perf_counter()
        motor.settings=Settings(airflow=.40,direction=(i//200%2)*135.)
        motor.tick(1./30.)
        pure.append(1000.*(perf_counter()-t))
    duration=perf_counter()-start
    end=resources()
    portable_cpu_percent=100.*(end["process_cpu_s"]-startup["process_cpu_s"])/duration
    paced_before=resources()
    start=perf_counter()
    overruns=0
    for i in range(150):
        due=start+(i+1)/30.
        motor.tick(1./30.)
        wait=due-perf_counter()
        if wait>0.:
            sleep(wait)
        else:
            overruns+=1
    paced_duration=perf_counter()-start
    paced_end=resources()
    paced_cpu_percent=100.*(paced_end["process_cpu_s"]-paced_before["process_cpu_s"])/paced_duration
    print("UES28_RESULT",samples,maximum_length,distribution(timing),distribution(pure),flush=True)
    atomic_json(OUT/"dynamics.json",{"status":"PASS","collision":"NOT_QUALIFIED","source_sha256":anatomy.source_sha256,
                "cases":summaries,"max_root_error_m":maximum_anchor,"max_lever_error_m":maximum_length,
                "matched_speed_test_without_collisions":matched,
                "body_mesh_exact_during_comparison":True,
                "exact_neutral":True,"updates":samples,"native_ms":distribution(timing),
                "portable_ms":distribution(pure),"portable_frames":len(pure),"portable_wall_s":duration,
                "portable_process_cpu_percent_one_core":portable_cpu_percent,"native_run_wall_s":perf_counter()-window,
                "portable_paced_30hz":{"frames":150,"wall_s":paced_duration,"overruns":overruns,
                    "process_cpu_percent_one_core":paced_cpu_percent,"before":paced_before,"after":paced_end},
                "native_begin":work_before,"portable_begin":startup,"portable_end":end,"fixed_scalp_vertices":len(scalp)})


if __name__=="__main__":
    main()
