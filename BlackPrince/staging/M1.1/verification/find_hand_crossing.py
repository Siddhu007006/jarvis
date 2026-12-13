"""Find and record reproducible geometry-positive opposing-hand probes."""
import json
import random
import sys
from pathlib import Path

import bpy

root=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(root/"movement_lab"))
from black_prince_movement_lab.generalized import Controller, normalized
from black_prince_movement_lab.motion import get_motion

m=get_motion()
m.rig.animation_data.action=None
m.body.data.shape_keys.animation_data.action=None
solver=Controller(m)
rng=random.Random(1161)
checks=[]
for attempt in range(140):
    common={"abd":rng.uniform(22,46),"flex":rng.uniform(34,72),"elbow":rng.uniform(45,96),
            "horiz":rng.uniform(20,59),"roll":rng.uniform(-12,23),"twist":rng.uniform(-19,19)}
    values={s:{**common,"dev":rng.uniform(-12,17),"wrist":rng.uniform(-16,19)} for s in ("L","R")}
    solver.pose(normalized(values))
    skin,cloth=solver.geometry.evaluated()
    hits=solver.geometry.collisions(skin,cloth,{})
    if hits["hands"]>4 and max(v for k,v in hits.items() if k!="hands")<=3:
        f, _, held, blocked=solver.safe_fraction(normalized(values),{})
        if f < .98 and blocked.get("hands",0)>3:
            checks.append({"seed":1161,"attempt":attempt,"joints":values,"unprotected":hits,
                           "path_fraction":f,"held":held,"rejected":blocked})
            if len(checks)>=3:
                break
assert checks
(root/"verification"/"guards_known_crossings.json").write_text(json.dumps(checks,indent=2),encoding="utf-8")
print("HAND_CROSSINGS",json.dumps(checks),flush=True)
