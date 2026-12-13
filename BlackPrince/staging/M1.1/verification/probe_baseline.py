"""Measure the pose-dependent failure independently of the R6 timeline."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np

root = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(root / "movement_lab"))
from black_prince_movement_lab.motion import PAIRS, get_motion, readco

m = get_motion()
m.rig.animation_data.action = None
m.body.data.shape_keys.animation_data.action = None
data = []
for axis in ("abd", "flex"):
    for angle in (90, 120, 145, 150, 155, 160):
        for side in ("L", "R", "B"):
            config = {"abd": 25, axis: angle, "elbow": 20, "roll": 15}
            values = {s: config for s in ("LR" if side == "B" else side)}
            m.apply(values)
            graph = bpy.context.evaluated_depsgraph_get()
            b = readco(m.body.evaluated_get(graph).data.vertices)
            c = readco(m.cloth.evaluated_get(graph).data.vertices)
            data.append({"axis": axis, "angle": angle, "side": side, "gaps_mm": {
                s: [[round(float(d)*1000, 3) for d in c[j]-b[i]] for i, j in PAIRS[s]]
                for s in values}, "r6_values": {s: [float(k.value) for k in m.corrective[s]] for s in values}})
    print("BASELINE_SWEEP", axis, flush=True)
(root / "verification" / "baseline_shoulder.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
