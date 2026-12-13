"""Isolated trial to test genuine rear-fold relief at the existing skin topology."""
import numpy as np

from .surface import normals, triangles


class PosteriorTrial:
    def __init__(self,body,rig,bind):
        self.body=body
        self.rig=rig
        self.indices=[]
        for v in body.data.vertices:
            x,y,z=bind[v.index]
            if not (.081<abs(x)<.169 and .021<y<.10 and 1.352<z<1.443):
                continue
            if any(g.weight>.55 and body.vertex_groups[g.group].name.startswith("BP4_ShoulderVolume_")
                   for g in v.groups):
                self.indices.append(v.index)
        self.indices=np.array(self.indices)
        faces=triangles(body)
        self.faces=faces[np.isin(faces,self.indices).any(axis=1)]
        self.target=normals(bind,self.faces)
        self.rest_area=np.linalg.norm(self.target,axis=1)
        self.offset_mask=np.zeros(len(bind))
        self.offset_mask[self.indices]=1.
        aliases={}
        for i in self.indices:
            aliases.setdefault(tuple(np.rint(bind[i]*100000)),[]).append(i)
        self.aliases=[v for v in aliases.values() if len(v)>1]
        self.influences=[]
        for i in self.indices:
            ws=[]
            for g in body.data.vertices[int(i)].groups:
                bone=rig.pose.bones.get(body.vertex_groups[g.group].name)
                if bone and bone.bone.use_deform and g.weight>0:
                    ws.append((bone,g.weight))
            total=sum(w for _,w in ws)
            self.influences.append([(bone,w/total) for bone,w in ws])
        self.shape=body.shape_key_add(name="UES-2.1 posterior isolated geometry trial",from_mix=False)
        self.bind=[self.shape.data[int(i)].co.copy() for i in self.indices]

    def apply(self,base):
        # Limited area restoration near the confirmed posterior fold. Work in the
        # original posed face tangent plane. Duplicates share a displacement.
        original=normals(base,self.faces).astype(float)
        sizes=np.linalg.norm(original,axis=1)
        unit=np.divide(original,sizes[:,None],out=np.zeros_like(original),where=sizes[:,None]>1e-10)
        active=(sizes<.5*self.rest_area)&(self.rest_area>1e-9)&(sizes>1e-10)
        faces,n,target=self.faces[active],unit[active],.5*self.rest_area[active]
        mobility=self.offset_mask[faces]
        moved=base.astype(float)
        for _ in range(6):
            p=moved[faces]
            gradients=np.cross(p[:,[1,2,0]]-p[:,[2,0,1]],n[:,None,:])
            area=np.einsum("ij,ij->i",n,np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]))
            energy=(mobility*np.sum(gradients*gradients,axis=2)).sum(axis=1)
            factor=np.maximum(0.,target-area)/np.maximum(energy,1e-12)
            push=gradients*mobility[:,:,None]*factor[:,None,None]
            change=np.zeros_like(moved)
            np.add.at(change,faces.reshape(-1),push.reshape(-1,3))
            change*=.22
            for cluster in self.aliases:
                change[cluster]=np.mean(change[cluster],axis=0)
            delta=moved+change-base
            length=np.linalg.norm(delta,axis=1,keepdims=True)
            moved=base+delta*np.minimum(1.,.004/np.maximum(length,1e-12))
        delta=moved-base
        safe=1.
        while safe>=.125:
            out=normals(base+safe*delta,self.faces)
            if np.all(np.einsum("ij,ij->i",original,out)>=.65*sizes*sizes-1e-16):
                break
            safe*=.5
        if safe<.125:
            safe=0.
        rig_rot=np.asarray(self.rig.matrix_world.to_3x3())
        to_rig=np.asarray((self.rig.matrix_world.inverted()@self.body.matrix_world).to_3x3())
        for i,source,weights in zip(self.indices,self.bind,self.influences):
            deform=sum(w*np.asarray((b.matrix@b.bone.matrix_local.inverted()).to_3x3()) for b,w in weights)
            correction=np.linalg.solve(rig_rot@deform@to_rig,safe*delta[i])
            self.shape.data[int(i)].co=tuple(float(x+y) for x,y in zip(source,correction))
        self.shape.value=1.
        return {"support_vertices":len(self.indices),"loaded_triangles":len(faces),"guard_scale":safe}

    def close(self):
        self.body.shape_key_remove(self.shape)
