
import numpy as np,bpy,os,sys
from pathlib import Path
b=Path(os.environ['BP7'])
sys.argv+=['--',str(b),'r3']
sys.path.insert(0,str(b));import validate as v
o=bpy.data.objects['body']; v.at(1); c=v.evaluate(o)
for f in (37,73,229,283):
 v.at(f);d=v.evaluate(o)
 for dx in (.000002,.000015):
  _,ids=np.unique(np.round(c/dx).astype(int),axis=0,return_inverse=True);ids=ids.ravel()
  pairs=[]
  seen={}
  for i,g in enumerate(ids):
   if c[i,2]<1.30 or abs(c[i,0])<.10 or abs(c[i,0])>.43: continue
   if g in seen:
    j=seen[g]; delta=float(np.linalg.norm(d[i]-d[j]))
    if delta>.0002:pairs.append((round(delta*1000,3),i,j,[round(float(k),5) for k in c[i]]))
   else: seen[g]=i
  print(f,dx,len(pairs),sorted(pairs,reverse=True)[:10],flush=True)

