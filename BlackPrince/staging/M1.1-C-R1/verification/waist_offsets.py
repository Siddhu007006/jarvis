from pathlib import Path
exec(compile(Path(__file__).with_name("trial_pose.py").read_text().split("for region in")[0],__file__,"exec"))
for dz,angle,finger in ((-.014,13.,(0.,-1.,-.05)),(-.018,8.,(.1,-1.,.24)),(0.,0.,(0.,-.8,-.6))):
    c.display(c.seed)
    route=c.plan_intents([SurfaceIntent("L","waist",dz,angle,finger_direction=finger)])
    print("WAIST",dz,angle,route.status,len(route.poses),[(round(e["palm_gap_mm"],3),e["patch_points_near"]) for e in c.last_anatomy.values()],flush=True)

