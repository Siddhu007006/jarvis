from pathlib import Path
exec(compile(Path(__file__).with_name("trial_pose.py").read_text().split("for region in")[0],__file__,"exec"))
for region in ("hips","waist","pelvis"):
 for dz,angle in ((.0,-14.),(.0,14.),(.013,0.),(-.013,0.),(.014,-12.),(.02,12.),
                  (.026,0.),(-.019,12.),(.0,24.),(.012,24.)):
    c.display(c.seed)
    t=c.resolve(SurfaceIntent("L",region,dz,angle))
    if not t:
        continue
    raw=c.candidates(t,c.seed[0])
    safe=c.pick_safe("L",c.seed,raw,True)
    print("SITE",region,dz,angle,tuple(round(x,3) for x in t.location),
          [(round(e["palm_gap_mm"],1),round(e["palm_angle_deg"],1),round(e["finger_angle_deg"],1),e["patch_points_near"],
            round(e["elbow"],1)) for _,p,e in safe[:3]],flush=True)

