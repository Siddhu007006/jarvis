import sys
from pathlib import Path
import bpy
import numpy as np
HERE=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
sys.path[:0]=[str(HERE),str(HERE.parent/"movement_lab")]
from mesh_screen import Screen,bind_controller
from black_prince_movement_lab.anatomical import AnatomicalController,SurfaceIntent,REGIONS
from black_prince_movement_lab.motion import get_motion
m=get_motion()
base=bind_controller(m)
c=AnatomicalController(m)
s=Screen(m)
for region in sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else REGIONS:
 for sides in (("L",),("L","R")):
    c.display(c.seed)
    request=[SurfaceIntent(side,region) for side in sides]
    for intent in request:
        t=c.resolve(intent,len(request)==2)
        print("TARGET",intent.region,intent.side, [round(x,3) for x in t.location] if t else None,flush=True)
        if t:
            for score,p,e in c.candidates(t,c.seed["LR".index(intent.side)])[:2]:
                print("BEST", score, [round(e[k],2) for k in ("palm_angle_deg","finger_angle_deg","palm_gap_mm","surface_error_mm")],
                      [round(e[k],1) for k in ("elbow","twist","wrist","dev")],flush=True)
    route=c.plan_intents(request)
    print("ROUTE",region,sides,route.status,route.policy,len(route.poses),round(route.runtime_ms),route.hit,flush=True)
    c.follow(route)
    print("EVIDENCE",[{k:(round(e[k],2) if e[k] is not None else None) for k in (
        "palm_angle_deg","finger_angle_deg","palm_gap_mm","patch_points_near","patch_depth_mm","surface_error_mm","target_wrist_error_mm")}
        for e in c.last_anatomy.values()],s.check(),flush=True)

