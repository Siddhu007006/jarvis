from pathlib import Path
exec(compile(Path(__file__).with_name("trial_pose.py").read_text().split("for region in")[0],__file__,"exec"))
from mathutils.bvhtree import BVHTree
from mathutils import Vector
b=m.body
b.data.calc_loop_triangles()
verts=[v.co for v in b.data.shape_keys.reference_key.data]
tree=BVHTree.FromPolygons(verts,[tuple(t.vertices) for t in b.data.loop_triangles],all_triangles=True)
for side in ("L","R"):
 limb=c.arms[side].limb
 for f,r in ((.045,0.),(.057,0.),(.036,0.),(.045,.009),(.045,-.009)):
  start=limb.hand.bone.head_local+limb.axis*f+limb.radial*r+limb.palm*.055
  hit,normal,index,dist=tree.ray_cast(start,-limb.palm,.08)
  print("PAD",side,f,r,.055-dist if hit else None,flush=True)

