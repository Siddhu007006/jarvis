"""Derive lip seams and record oral topology attachment witnesses from the Master."""
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.ues.publication import atomic_json,read,sha

OUT=ROOT/"staging/UES-2.7/verification"
d=read(OUT/"source.json")
assert sha(bpy.data.filepath)==d["master_sha256"]
body=bpy.data.objects["body"]
keys=body.data.shape_keys.key_blocks
v=np.array([tuple(x.co) for x in keys[0].data])
open_pos=np.array([tuple(x.co) for x in keys["大開口"].data])
parts={}
names=("tongue_support","tongue_surface","neck_ring","face","upper_lip","lower_lip","cavity","upper_teeth","lower_teeth")
for name,raw in zip(names,d["islands"],strict=True):
    i=np.array(raw["ids"])
    parts[name]=raw["ids"]
    print(name,len(i),i[0],np.round(v[i].min(axis=0)*1000,2),np.round(v[i].max(axis=0)*1000,2),flush=True)
up,lo=(np.array(parts[n]) for n in ("upper_lip","lower_lip"))
dist=np.linalg.norm(v[up,None,:]-v[lo][None,:,:],axis=2)
pairs=[]
for a,b in enumerate(dist.argmin(axis=1)):
    u,l=up[a],lo[b]
    gap=np.linalg.norm(open_pos[u]-open_pos[l])
    if dist[a,b]<.0007 and abs(v[u,0])<.0135 and gap>.001:
        pairs.append((int(u),int(l),float(dist[a,b]),float(gap)))
pairs=sorted(pairs,key=lambda pair:v[pair[0],0])
x=(v[up,0].max()+v[lo,0].max())/2
print("LIP pairs",len(pairs), "wide (mm)",x*2000.,[(round(v[i,0]*1000,2),
     round(dist0*1000,2),round(wide*1000,2)) for i,_,dist0,wide in pairs],flush=True)
assert len(pairs)>4
atomic_json(OUT/"landmarks.json",{"master_sha256":d["master_sha256"],"parts":parts,
                            "seam_pairs":pairs,
                            "cavity_closed_source_mesh":False,
                            "tongue_bone_has_weights":False})
