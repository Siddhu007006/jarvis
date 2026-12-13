
import json, os, sys
from pathlib import Path
import bpy, numpy as np
b=Path(os.environ['BP7'])
sys.argv+=['--',str(b),'r2']
sys.path.insert(0,str(b))
import validate as v
v.at(1)
S={o.name:v.Surface(o) for o in v.SC.objects if o.type=="MESH"}
for n,p in json.loads((b/'source_partitions.json').read_text()).items():
 S[n].parts={k:np.asarray(x,dtype=int) for k,x in p.items()}
for f in (37,73,217,229,283):
 v.at(f); c={n:v.evaluate(s.obj) for n,s in S.items()}
 h=v.collisions_mesh(S,c)
 print(f)
 for k,(pairs,d) in h.items():
  if not pairs or k[2]!='arm_L':continue
  _, n, part, m,_=k
  t=np.array(sorted({i for i,j in pairs})); ids=np.unique(S[n].t[t])
  pos=c[n][ids]; rest=S[n].ref[ids]
  print(k,"count",len(pairs),"depth",d,"rest",np.vstack([rest.min(axis=0),rest.max(axis=0)]).round(4).tolist(),"pose",np.vstack([pos.min(axis=0),pos.max(axis=0)]).round(4).tolist())

