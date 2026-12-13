from pathlib import Path
exec(compile(Path(__file__).with_name("trial_pose.py").read_text().split("for region in")[0],__file__,"exec"))
cases = [
 ("hips","R",.012,12.,None),("hips","R",.024,12.,None),("hips","R",0.,-12.,None),
 ("hips","R",.012,-7.,None),("hips","R",.020,-10.,None),("hips","R",0.,8.,None),
 ("waist","L",-.014,5.,(0,-1.,0)),("waist","L",-.018,0.,(.1,-1.,.24)),
 ("waist","R",-.014,5.,(0,-1.,-.05)),("waist","L",0.,-8.,(0,-.8,-.6)),
 ("pelvis","R",0.,-8.,(0,-1.,-.16)),("pelvis","L",0.,-8.,(0,-1.,-.16)),
 ("pelvis","R",.016,4.,(0,-.90,-.29)),("pelvis","L",.009,-12.,(0,-.6,-.48)),
]
for region,side,dz,az,finger in cases:
 c.display(c.seed)
 t=c.resolve(SurfaceIntent(side,region,dz,az,finger_direction=finger))
 if t:
    near=c.pick_safe(side,c.seed,c.candidates(t,c.seed["LR".index(side)]),True)
    print("SITE",region,side,dz,az,finger,
          [(round(e["palm_gap_mm"],2),round(e["palm_angle_deg"],1),round(e["finger_angle_deg"],1),
            e["patch_points_near"]) for _,p,e in near[:2]],flush=True)

