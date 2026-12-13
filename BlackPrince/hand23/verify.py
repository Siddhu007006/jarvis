"""Evaluate the new hand chart, proxy contacts and actual mesh in Blender."""
from itertools import combinations
from pathlib import Path
from random import Random
import runpy
from statistics import median
import sys
from time import perf_counter

import bpy
from mathutils import Vector,Quaternion
from mathutils.bvhtree import BVHTree
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent),str(ROOT/"verification")]
from BlackPrince.arm22.profile import ArmMove, ElbowGoal
from BlackPrince.hand23.contact import fixture, object_feedback, object_pose, oppose, opposition_feedback, preshape
from BlackPrince.hand23.profile import DIGITS, HandGoal, HandMove, curl, engine
from BlackPrince.hand23.surface import PalmCorrective, mirror
from BlackPrince.shoulder21.profile import SIDES, ShoulderGoal
from BlackPrince.shoulder21.surface import normals, triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json,sha
from BlackPrince.ues2.blender_surface import coordinates

OUT=ROOT/"staging/UES-2.3/verification"
MASTER=ROOT/"BlackPrince_Master.blend"
DETACH=runpy.run_path(str(ROOT/"ues/verify_blender.py"),run_name="hand_bind")["detached"]


class MeshReview:
    def __init__(self,body,frame,bind):
        self.bind=bind
        self.frame=frame
        names={frame.body.segments[k].bone:d for d,c in frame.digits.items() for k in c}
        tags={}
        strong={}
        for v in body.data.vertices:
            groups={body.vertex_groups[w.group].name:w.weight for w in v.groups}
            scores={d:sum(w for name,w in groups.items() if names.get(name)==d) for d in frame.digits}
            d=max(scores,key=scores.get)
            if scores[d]>.52:
                tags[v.index]=d
            for d,chain in frame.digits.items():
                k=chain[-1]
                if groups.get(frame.body.segments[k].bone,0.)>.42:
                    tail=np.array(frame.bind[k].point((0.,frame.body.segments[k].length_m,0.)))
                    rel=bind[v.index]-tail
                    head=np.array(frame.bind[k].position_m)
                    axis=(tail-head)/np.linalg.norm(tail-head)
                    if rel @ axis > -.006 and np.linalg.norm(rel)<.020:
                        strong.setdefault(d,[]).append(v.index)
        all_faces=triangles(body)
        self.tris={}
        for d in frame.digits:
            mask=np.array([tags.get(i)==d for i in range(len(bind))])
            self.tris[d]=all_faces[mask[all_faces].all(axis=1)]
        wrist = np.array(frame.base.position_m)
        mid = np.array(frame.bind[frame.digits["middle"][0]].position_m)
        longitudinal = mid-wrist
        length=np.linalg.norm(longitudinal)
        rel=bind-wrist
        axial=rel@longitudinal/length
        radial=np.linalg.norm(rel-axial[:,None]*longitudinal/length,axis=1)
        wrist_mask=(abs(axial)<.024)&(radial<.051)
        palm_mask=(axial>.017)&(axial<length+.004)&(radial<.048)
        self.sections={"wrist":all_faces[wrist_mask[all_faces].all(axis=1)],
                       "palm":all_faces[palm_mask[all_faces].all(axis=1)]}
        self.pads={d:np.array(strong.get(d,()),dtype=int) for d in frame.digits}
        assert all(len(v) for v in self.tris.values()) and all(len(v) for v in self.pads.values())

    @staticmethod
    def tree(coords,faces):
        vertices,indices=np.unique(faces,return_inverse=True)
        return BVHTree.FromPolygons(coords[vertices].tolist(),indices.reshape(-1,3).tolist(),all_triangles=True)

    def strain(self,coords,faces):
        old=np.linalg.norm(normals(self.bind,faces),axis=1)
        now=np.linalg.norm(normals(coords,faces),axis=1)
        ratio=now[old>1e-9]/old[old>1e-9]
        return {"triangles":len(ratio),"p05":float(np.percentile(ratio,5)),
                "min":float(ratio.min()),"under_half":int((ratio<.5).sum()),
                "over_double":int((ratio>2.).sum())}

    def measure(self,coords):
        trees={d:self.tree(coords,f) for d,f in self.tris.items()}
        pairs={}
        for a,b in combinations(trees,2):
            hits=trees[a].overlap(trees[b])
            if hits:
                pairs[f"{a}-{b}"]=len(hits)
        distances={}
        for d in DIGITS:
            a,b=coords[self.pads["thumb"]],coords[self.pads[d]]
            distances[d]=float(np.linalg.norm(a[:,None]-b[None,:],axis=2).min())
        return {"distal_pad_min_vertex_gaps_m":distances,"cross_digit_bvh_pairs":pairs,
                "strain":{d:self.strain(coords,f) for d,f in (self.tris|self.sections).items()}}

    def object_distances(self,coords,wrist,obj):
        from BlackPrince.ues.anatomy import inverse,rotate
        q=inverse(wrist.orientation_xyzw)
        xyz=coords-np.asarray(wrist.position_m)
        matrix=np.array([rotate(q,v) for v in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))]).T
        local=xyz@matrix.T
        return {d:float(np.min(obj.distance(local[np.unique(fs)]))) for d,fs in self.tris.items()}


def render_skin(context,skin,frame,wrist,case,marker,*,side="left"):
    scene=context.scene
    scene.render.engine="BLENDER_WORKBENCH"
    scene.display.shading.light="STUDIO"
    scene.display.shading.color_type="OBJECT"
    scene.display.shading.show_cavity=True
    scene.display.shading.cavity_type="BOTH"
    scene.render.resolution_x=390
    scene.render.resolution_y=310
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    skin.color=(.80,.56,.43,1.)
    camera=scene.camera
    if camera is None or camera.name!="Hand detail":
        camera=bpy.data.objects.new("Hand detail",bpy.data.cameras.new("Hand detail"))
        scene.collection.objects.link(camera)
        scene.camera=camera
    camera.data.type="ORTHO"
    camera.data.ortho_scale=.255
    center=Vector(wrist.point(tuple(.076*v for v in frame.axis)))
    side_sign=1 if side=="left" else -1
    for view,vector in (("palmar",(0,-.10,-1)),("dorsal",(0,-.15,1)),
                        ("radial",(0.,-1,.2)),("quarter",(.50*side_sign,-.63,-.55))):
        camera.location=center+Vector(vector).normalized()
        camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath=str(OUT/"renders"/f"{case}-{marker}-{view}.png")
        bpy.ops.render.render(write_still=True)


def main():
    (OUT/"renders").mkdir(parents=True,exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(MASTER),use_scripts=False)
    body=load_anatomy()
    assert body.source_sha256==sha(MASTER)
    context=bpy.context
    rig=DETACH(context.scene)
    skin=bpy.data.objects["body"]
    for obj in context.scene.objects:
        if obj.type=="MESH" and obj.data.shape_keys:
            for k in tuple(obj.data.shape_keys.key_blocks)[1:]:
                k.value=0.
    context.view_layer.update()
    start=coordinates(skin)
    m=engine(body)
    model=m.kinematics.anatomy
    morph=PalmCorrective(skin,rig,model)
    checks={s:MeshReview(skin,h,start) for s,h in model.hands.items()}
    bind_skin={s:r.measure(start) for s,r in checks.items()}
    arms=ArmMove(ElbowGoal(64.,19.),ElbowGoal(69.,31.),
                 ShoulderGoal(62.,49.,6.),ShoulderGoal(65.,55.,-6.))
    both=lambda h:HandMove(h,h)
    candidates=[("wrist_flex",both(HandGoal(wrist=(51.,9.))),{}),
                ("wrist_ext",both(HandGoal(wrist=(-45.,-12.))),{}),
                ("wrist_deviation",both(HandGoal(wrist=(10.,-28.))),{}),
                ("palm_cup",both(HandGoal(palm=(23.,15.))),{}),
                ("palm_flatten",both(HandGoal(palm=(0.,-8.))),{}),
                ("finger_rest",both(HandGoal(fingers=curl(0.))),{}),
                ("finger_curl",both(HandGoal((20.,-13.),(16.,9.),curl(.9))),{}),
                ("combined_arm_hand",HandMove(HandGoal((26.,9.),(14.,8.),curl(.4)),
                                             HandGoal((-18.,-21.),(12.,7.),curl(.57)),arms),{})]
    for side,h in model.hands.items():
        for d in DIGITS:
            goal,evidence=oppose(h,HandGoal(palm=(15.,6.),fingers=curl(.6)),d)
            candidates.append((f"{side}_{d}_opposition",HandMove(**{side:goal}),{side:("opposition",evidence)}))
            if d in ("index","little"):
                safer,evidence=oppose(h,HandGoal(palm=(15.,6.),fingers=curl(.15)),d,clearance_m=.0045)
                candidates.append((f"{side}_{d}_clearance",HandMove(**{side:safer}),{side:("opposition",evidence)}))
        # Holding the other joints open isolates MCP spread and the PIP/DIP.
        for j in range(3):
            angles=[0.,0.,0.,0.]
            angles[j]=44.
            angles[3]=9.
            goal=HandGoal().finger("index",*angles)
            candidates.append((f"{side}_joint_{j}",HandMove(**{side:goal}),{}))
    for kind,radius in (("cylinder",.016),("cylinder",.027),("box",.019),("sphere",.018),("sphere",.031)):
        item={}
        poses={}
        for side,h in model.hands.items():
            obj=fixture(h,kind,radius)
            poses[side],fe=object_pose(h,preshape(radius),obj)
            item[side]=("object",(obj,fe))
        candidates.append((f"{kind}_{1000*radius:g}mm",HandMove(**poses),item))
    rng=Random(372303)
    for i in range(5):
        goals=[HandGoal((rng.uniform(-32,35),rng.uniform(-14,12)),
               (rng.uniform(4,22),rng.uniform(-4,12)),curl(rng.uniform(.2,.75),splay=rng.uniform(-7,12)),
               (rng.uniform(-10,43),rng.uniform(1,31),rng.uniform(0,42),17.,25.)) for _ in SIDES]
        candidates.append((f"held_out_{i+1}",HandMove(*goals,arms),{}))
    results=[]
    timings=[]
    samples=0
    max_native=0.
    max_shape=0.
    support=set().union(*(set(p.ids) for p in morph.patches.values()))
    chosen={"palm_cup","left_index_opposition","right_little_opposition","finger_curl",
            "left_index_clearance","right_little_clearance"}
    for name,move,contacts in candidates:
        result=m.submit("verification",move.compile(m))
        assert result.status=="accepted",result
        while m.active:
            tick=perf_counter()
            result=m.tick(1/30)
            mirror(rig,m)
            morph.update(context,m)
            timings.append((perf_counter()-tick)*1000)
            samples+=1
            for h in model.hands.values():
                for k in (h.wrist,*h.parents):
                    bone=rig.pose.bones[model.segments[k].bone]
                    q=m.state.pose.transforms[k]
                    max_native=max(max_native,(bone.head-Vector(q.position_m)).length)
                    from BlackPrince.ues.anatomy import Transform
                    bq=bone.matrix.to_quaternion()
                    reference=Quaternion((q.orientation_xyzw[3],*q.orientation_xyzw[:3]))
                    assert abs(bq.dot(reference))>1.-3e-6,(name,k,tuple(bq),tuple(reference))
        assert result.status=="reached",(name,result)
        correct=coordinates(skin)
        morph.shape.value=0.
        context.view_layer.update()
        raw=coordinates(skin)
        delta=np.linalg.norm(correct-raw,axis=1)
        max_shape=max(max_shape,float(delta.max()))
        assert set(np.flatnonzero(delta>2e-7))<=support
        poses=m.state.pose.transforms
        scored={}
        goals=model.hand_goals(m.state)
        for side,(kind,data) in contacts.items():
            frame=model.hands[side]
            if kind=="opposition":
                scored[side]=opposition_feedback(frame,goals[side],data["digit"],
                      pad_offset=np.asarray(data["target_offset_palm_m"]))
            else:
                obj,_=data
                item=object_feedback(frame,goals[side],obj)
                item["mesh_digit_vertex_min_sdf_m"]=checks[side].object_distances(correct,poses[frame.wrist],obj)
                scored[side]=item
        results.append({"case":name,"feedback":model.hand_feedback(m.state),"contact":scored,
                        "raw":{s:p.measure(raw) for s,p in checks.items()},
                        "corrected":{s:p.measure(correct) for s,p in checks.items()},
                        "shape_peak_m":float(delta.max())})
        if name in chosen:
            side="right" if name.startswith("right_") else "left"
            frame=model.hands[side]
            render_skin(context,skin,frame,poses[frame.wrist],name,"raw",side=side)
            morph.update(context,m)
            render_skin(context,skin,frame,poses[frame.wrist],name,"corrected",side=side)
        print("UES23_CASE",name,samples,round(delta.max()*1000,2),flush=True)
    assert max_native<.00002,max_native
    result=m.submit("verification",both(HandGoal(fingers=curl(1.))).compile(m))
    assert result.status=="accepted"
    for _ in range(3):
        m.tick(.033)
    assert m.cancel("verification").status=="cancelling"
    stop=0
    while m.active and stop<200:
        result=m.tick(.05)
        stop+=1
    assert result.status=="cancelled"
    m.reset("verification")
    mirror(rig,m)
    morph.update(context,m)
    neutral=float(np.max(abs(coordinates(skin)-start)))
    assert neutral<2e-7
    morph.close()
    assert sha(MASTER)==body.source_sha256
    atomic_json(OUT/"hand.json",{"master_sha256":body.source_sha256,"frames":samples,"paths":len(results),
       "native_head_max_error_m":max_native,"neutral_max_error_m":neutral,"max_palm_effect_m":max_shape,
       "cancelled_within_ticks":stop,"palm_support_vertices":len(support),"baseline_skin":bind_skin,
       "median_ms":median(timings),"p95_ms":float(np.percentile(timings,95)),"max_ms":max(timings),
       "results":results})
    print("UES23_PASS_CONTROL",samples,len(results),max_native,flush=True)


if __name__=="__main__":
    main()
