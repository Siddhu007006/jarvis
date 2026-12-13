from pathlib import Path
exec(compile(Path(__file__).with_name("trial_pose.py").read_text().split("for region in")[0],__file__,"exec"))
for region in REGIONS:
 c.display(c.seed)
 target=c.resolve(SurfaceIntent("L",region))
 rows=c.candidates(target,c.seed[0])
 for index,(q,p,e) in enumerate(rows):
  angles=[round(e[k],1) for k in ("palm_angle_deg","finger_angle_deg","palm_gap_mm")]
  cur=(p,c.seed[1])
  points=c.centers(cur)
  hit=c.refined.sweep(points,points,margin=.001)
  c.display(cur)
  results=s.check()
  actual=[results[k] for k in ("L:body","L:clothing","opposing limbs")]
  print(region,index,angles,actual,(hit.member,hit.obstacle,round(hit.depth_m*1000)) if hit else None,
        [round(k,3) for k in e["elbow_m"]],flush=True)

