import sys
from pathlib import Path
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"movement_lab"),str(root/"verification")]
sys.dont_write_bytecode=True
from black_prince_movement_lab.motion import get_motion
from mesh_screen import bind_controller,get_points
m=get_motion()
c=bind_controller(m)
for name in ("hips","spine","chest","arm_Upper_L","leg_Upper_L","skirtroot"):
 b=m.rig.pose.bones[name]
 print(name,tuple(b.head), tuple(b.tail))
a=c.arms["L"].limb
print("axis, radial, palm",tuple(a.axis),tuple(a.radial),tuple(a.palm))
palm=m.body.data.shape_keys.reference_key
q=np.array([tuple(v.co-a.hand.bone.head_local) for v in palm.data])
axes=np.array([tuple(a.axis),tuple(a.radial),tuple(a.palm)])
q=q@axes.T
for f in (.022,.037,.047,.060,.073,.086,.105,.126):
 v=q[(abs(q[:,0]-f)<.006)&(abs(q[:,1])<.056)]
 if len(v): print("HAND",f,np.round(v.min(0),4),np.round(v.max(0),4))
for ob in (m.body,m.cloth):
 data=ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
 data.calc_loop_triangles()
 tree=BVHTree.FromPolygons(get_points(ob),[tuple(t.vertices) for t in data.loop_triangles],all_triangles=True)
 for z in (1.005,1.055,1.105,1.145,1.185,1.225,1.265,1.305,1.345):
  for xy in ((1,0),(1,-.45),(.71,-.71),(0,1),(.35,1)):
   d=Vector((*xy,0.)).normalized()
   h,n,i,dist=tree.ray_cast(Vector((0,0,z))+d*.45,-d,.45)
   if h: print(ob.name,z,xy,tuple(round(x,3) for x in h),tuple(round(x,2) for x in n))

