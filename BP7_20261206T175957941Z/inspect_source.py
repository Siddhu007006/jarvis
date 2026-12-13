
import bpy, json, os, numpy as np
from pathlib import Path
from mathutils import Vector
out=Path(os.environ['BP7'])
s=bpy.context.scene
a=bpy.data.objects['Armature']
def vec(v):return [round(x,6) for x in v]
def mat(m):return [vec(v) for v in m]
print('SCENE', s.frame_start,s.frame_end,'cameras',list(bpy.data.cameras.keys()),'space',mat(a.matrix_world),'addons',list(bpy.context.preferences.addons.keys()),flush=True)
print('VRM extension', hasattr(a.data,'vrm_addon_extension'),flush=True)
keys=[1,19,37,73,85,97,109,145,157,169,181,199,217,223,229,241,253,265,283,301,337]
bones=[b for b in a.pose.bones if any(t in b.name.casefold() for t in ['arm','hand','shoulder'])]+[b for b in a.pose.bones if b.name in ['spine','chest','upperChest']]
morphs={}
for o in bpy.context.scene.objects:
 if o.type=='MESH':
  morphs[o.name]=list(o.data.shape_keys.key_blocks.keys()) if o.data.shape_keys else []
  print('MESH',o.name,len(o.data.vertices),len(o.data.polygons),[m.name for m in o.data.materials], 'keys', len(morphs[o.name]),[(m.name,m.type,getattr(m,'vertex_group',''),getattr(m,'strength',None)) for m in o.modifiers])
for b in bones:
 print('BONE', b.name, b.parent.name if b.parent else '',b.rotation_mode,vec(b.bone.head_local),vec(b.bone.tail_local),b.bone.use_deform,[(c.name,c.type,c.influence) for c in b.constraints])
print('ACTIONS',[(z.name,z.frame_range[:]) for z in bpy.data.actions], a.animation_data.action.name, [(t.name,len(t.strips)) for t in a.animation_data.nla_tracks])
for text in bpy.data.texts: print('TEXT NAME',text.name)
d={}
for f in keys:
 s.frame_set(f)
 d[f]={b.name:{'head':vec(b.head),'tail':vec(b.tail),'axes':mat(b.matrix.to_3x3()),'local':vec(b.rotation_quaternion),'euler':vec(b.rotation_euler)} for b in bones}
(out/'source_rig.json').write_text(json.dumps({'bones':d,'morphs':morphs},indent=2))

