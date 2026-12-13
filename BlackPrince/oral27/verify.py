"""Native mesh, contact witnesses and historical composition verification."""
from pathlib import Path
from random import Random
import sys
from time import perf_counter

import bpy
from mathutils.bvhtree import BVHTree
import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.face26r2.surface import ReconstructedSurface
from BlackPrince.face26r2.verify import ratios
from BlackPrince.hand23.surface import mirror
from BlackPrince.oral27.audit import OUT, render
from BlackPrince.oral27.profile import LABELS, UNSIGNED, OralGoal, OralMove, engine
from BlackPrince.oral27.review_plan import CASES, compiled, plan
from BlackPrince.oral27.surface import OralSurface
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, sha
from BlackPrince.ues2.blender_surface import coordinates


def sample_stats(values):
    return dict(zip(("p50", "p95", "max"), np.percentile(values, (50, 95, 100)).tolist()))


def main():
    definition = load_anatomy()
    source = sha(bpy.data.filepath)
    assert source == definition.source_sha256
    ctx = bpy.context
    rig = DETACH(ctx.scene)
    skin = bpy.data.objects["body"]
    keys = skin.data.shape_keys.key_blocks
    key_names = tuple(k.name for k in keys)
    for k in tuple(keys)[1:]:
        k.value = 0.
    motor = engine(definition)
    model = motor.kinematics.anatomy

    def apply(surface):
        mirror(rig, motor)
        surface.update(motor)
        ctx.view_layer.update()

    # Measure exact inherited composition on the same physical pose and co.
    inherited, timing, records = {}, [], {}
    shape = ReconstructedSurface(skin)

    def run(entry):
        result = motor.submit("verify", compiled(entry, model))
        assert result.status == "accepted", (entry, result)
        n = 0
        while motor.active:
            start = perf_counter()
            result = motor.tick(1./30.)
            apply(shape)
            timing.append(1000.*(perf_counter()-start))
            n += 1
            assert n < 250
        assert result.status == "reached", result
        return n, coordinates(skin)

    def reset():
        motor.reset("verify")
        apply(shape)
        return coordinates(skin)

    neutral = reset()
    for case in ("face", "head"):
        _, face, eyes, head = plan(case)[0]
        reset()
        _, inherited[case] = run((OralMove(OralGoal()), face, eyes, head))

    shape.close()
    shape = OralSurface(skin)
    assert np.array_equal(reset(), neutral)
    regional = triangles(skin)
    regional = regional[np.isin(regional, shape.local).all(axis=1)]
    subsets = dict(shape.parts, tongue=shape.tongue)
    tooth_pairs = (("upper_lip","upper_teeth"), ("lower_lip","lower_teeth"),
                  ("tongue","upper_teeth"), ("tongue","lower_teeth"), ("tongue","cavity"))

    def inspect(xyz):
        trees = {key:BVHTree.FromPolygons(xyz.tolist(),regional[np.isin(regional,subsets[key]).all(axis=1)].tolist(),
                                           all_triangles=True)
                 for key in {part for pair in tooth_pairs for part in pair}}
        return {"triangle_overlap_candidates": {f"{a}/{b}":len(trees[a].overlap(trees[b])) for a,b in tooth_pairs},
                "directional_mesh_travel": shape.measure(xyz),
                "regional_triangle_quality":ratios(neutral,xyz,regional)}

    records["neutral"] = inspect(neutral)
    for case, target in inherited.items():
        _, face, eyes, head = plan(case)[0]
        reset()
        _, xyz = run((OralMove(OralGoal()), face, eyes, head))
        assert np.array_equal(xyz, target),case

    sweeps = {}
    for name in LABELS:
        signs = (1.,) if name in UNSIGNED else (1.,-1.)
        for sign in signs:
            reset()
            levels = []
            opening = .66 if name in ("extension","tip","body","curl","tongue_side") else .20 if name=="seal" else 0.
            resting = OralGoal(opening=opening)
            _, witness = run((OralMove(resting),None,None,None))
            ids = shape.tongue if opening == .66 else shape.local
            for level in (.25,.50,.75,1.):
                raw = {"opening": opening, name: sign*level}
                n, xyz = run((OralMove(OralGoal(**raw)),None,None,None))
                travel = np.linalg.norm(xyz[ids]-witness[ids],axis=1)*1000.
                assert np.isfinite(xyz).all() and travel.max() > .012 and n > 1,(name, sign, level, travel.max())
                levels.append({"level":level,"moving_vertices_above_point_01_mm":int((travel>.01).sum()),
                               "p90_mm":float(np.percentile(travel,90)),"max_mm":float(travel.max()),"ticks":n})
            sweeps[f"{name}:{sign:+.0f}"] = levels

    for case, _, _ in CASES:
        reset()
        rows=[]
        for i, entry in enumerate(plan(case),1):
            n, xyz = run(entry)
            row=inspect(xyz)
            row["ticks"]=n
            row["local_shape_metrics"]=shape.metrics
            row["feedback"]=model.oral_feedback(motor.state)
            rows.append(row)
            if case not in ("jaw","lips","shape","corners") or i==len(plan(case)):
                render(ctx,f"{case}-{i}",("front","side","quarter","inside"))
            if case in ("opening","tongue","head") and i==1:
                render(ctx,f"{case}-dressed",("front","quarter"),dressed=True)
        records[case]=rows

    opened = records["opening"][0]["local_shape_metrics"]
    closed = records["opening"][-1]["local_shape_metrics"]
    assert opened["centre_lip_gap_mm"] > 10. and closed["seam_max_mm"] < .01,(opened,closed)
    assert np.linalg.norm(opened["upper_teeth_xyz_mm"]) < .001
    assert opened["lower_teeth_xyz_mm"][2] < -8.
    assert records["tongue"][-1]["local_shape_metrics"]["tongue_front_y_mm"] < records["tongue"][0]["local_shape_metrics"]["tongue_front_y_mm"] - 8.
    for i in range(4):
        reset()
        rand=Random(2700+i)
        a=OralGoal(opening=rand.uniform(.23,.73),glide=rand.uniform(-.63,.63),lateral=rand.uniform(-.69,.69),
                   extension=rand.uniform(-.25,.67),tongue_side=rand.uniform(-.62,.62),
                   tip=rand.uniform(-.50,.50),rounding=rand.uniform(.08,.7),upper_lift=rand.uniform(-.45,.67),
                   left_corner=rand.uniform(-.55,.55),right_corner=rand.uniform(-.58,.58))
        first=run((OralMove(a),None,None,None))[1]
        records[f"mixed-{i+1}"]=inspect(first)
        assert np.array_equal(reset(),neutral)
        assert np.array_equal(first,run((OralMove(a),None,None,None))[1])
    assert np.array_equal(reset(),neutral)
    shape.close()
    assert tuple(k.name for k in keys)==key_names
    assert sha(bpy.data.filepath)==source
    atomic_json(OUT/"oral_verification.json",{"articulation":"PASS","contact":"NOT_QUALIFIED","owner":"NOT_TESTED",
                "master_sha256":source,"blender":bpy.app.version_string,"isolated_sweeps":sweeps,"cases":records,
                "timing_ms_motor_and_native_update":sample_stats(timing),"ticks":len(timing),
                "inherited_composition_exact":list(inherited),"exact_neutral_reset":True})
    print("UES27_RESULT",len(sweeps),len(records),len(timing),sample_stats(timing))


if __name__=="__main__":
    main()
