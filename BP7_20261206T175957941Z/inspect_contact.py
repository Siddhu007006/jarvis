
import bpy,numpy as np
from collections import defaultdict
b=bpy.data.objects['body']; a=bpy.data.objects['Armature']
bpy.context.scene.frame_set(229)
bpy.context.view_layer.update(); eo=b.evaluated_get(bpy.context.evaluated_depsgraph_get()); m=eo.to_mesh()
for side in ['L','R']:
 out=defaultdict(list)
 for v in b.data.vertices:
  n=b.vertex_groups[max(v.groups,key=lambda g:g.weight).group].name if len(v.groups) else ''
  if n.endswith('_'+side) and n.startswith(('hand','thumb','index','middle','ring','little','arm')):
   pt=eo.matrix_world @ m.vertices[v.index].co
   out[n].append((pt.x*(1 if side=='L' else -1),v.index))
 for k,x in sorted(out.items()):
  x.sort()
  print(k,len(x),'min',x[0], 'p10/p50',np.percentile([p[0] for p in x],[10,50]).tolist())
print('names', [p.name for p in a.pose.bones if p.name.startswith(('thumb','index','ring','middle','little'))][:28])

