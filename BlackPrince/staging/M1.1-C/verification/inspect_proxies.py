"""Inspect the unmodified character envelope and joint frames in Blender."""
import bpy
from mathutils import Vector
import numpy as np

rig=bpy.data.objects["Armature"]
bpy.context.scene.frame_set(1)
for side in ("L","R"):
    for key in ("arm_Upper","arm_Lower","hand","index1","middle1","middle3","little1"):
        b=rig.pose.bones.get(f"{key}_{side}")
        if b:
            print(b.name, tuple(round(x,4) for x in b.head),tuple(round(x,4) for x in b.tail),
                  "bind",tuple(round(x,4) for x in b.bone.head_local))
for n in ("body","cloth1"):
    ob=bpy.data.objects[n].evaluated_get(bpy.context.evaluated_depsgraph_get())
    a=np.array([tuple(ob.matrix_world@v.co) for v in ob.data.vertices])
    for z in np.arange(.72,1.47,.04):
        q=a[(abs(a[:,2]-z)<.025)&(abs(a[:,0])<.33)]
        if len(q):
            print(n,round(z,2),len(q),np.round(q.min(axis=0),3),np.round(q.max(axis=0),3))

