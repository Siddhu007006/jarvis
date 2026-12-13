"""Apply the shared arch to the pinned palm skin while preserving digit articulation."""
import numpy as np

from BlackPrince.arm22.surface import bone_map, magnitude, safe_scale
from BlackPrince.hand23.surface import PalmCorrective
from BlackPrince.hand23r1.arch import smooth
from BlackPrince.ues.anatomy import rotate
from BlackPrince.ues2.blender_surface import coordinates

SHAPE="UES-2.3-R1 smooth palm arch"
MAX_SHIFT_M=.010


class Patch:
    def __init__(self,body,rig,frame,basis,faces):
        self.frame=frame
        q=frame.base.orientation_xyzw
        matrix=np.array([rotate(q,a) for a in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))]).T
        local=(basis-frame.base.position_m) @ matrix
        s,u,v=(local @ a for a in (frame.axis,frame.radial,frame.palmar))
        wrist=frame.body.segments[frame.wrist].bone
        palm_bones={frame.body.segments[c[0]].bone for d,c in frame.digits.items() if d!="thumb"}
        mask=(s>.009)&(s<frame.palm_length+.014)&(abs(u)<.052)&(abs(v)<.031)
        gain=smooth((s-.009)/.030)*smooth((frame.palm_length+.014-s)/.025)
        gain*=smooth((.052-abs(u))/.015)*smooth((.031-abs(v))/.015)
        rows={}
        gains={}
        for i in np.flatnonzero(mask):
            row={body.vertex_groups[w.group].name:w.weight for w in body.data.vertices[int(i)].groups
                 if (bone:=rig.pose.bones.get(body.vertex_groups[w.group].name)) is not None and bone.bone.use_deform}
            full=sum(row.values())
            if not full:
                continue
            wrist_weight=row.get(wrist,0.)/full
            rays=sum(row.get(x,0.) for x in palm_bones)/full
            influence=float(gain[i])*float(smooth((wrist_weight+.6*rays-.27)/.55))
            if influence<1e-5:
                continue
            rows[i]={k:w/full for k,w in row.items()}
            gains[i]=influence
        self.ids=np.array(list(rows),dtype=int)
        if not len(self.ids):
            raise ValueError("No palm skin support on this baseline")
        self.local=local[self.ids]
        self.gain=np.array([gains[i] for i in self.ids])
        self.faces=faces[np.isin(faces,self.ids).any(axis=1)]
        self.bones=[rig.pose.bones[k] for k in sorted({k for x in rows.values() for k in x})]
        self.inv=[b.bone.matrix_local.inverted() for b in self.bones]
        self.weights=np.array([[rows[i].get(b.name,0.) for b in self.bones] for i in self.ids])
        _,self.alias=np.unique(np.round(basis[self.ids],6),axis=0,return_inverse=True)
        self.count=np.bincount(self.alias)[:,None]

    def evaluate(self,current,goal,wrist):
        matrix=np.array([rotate(wrist.orientation_xyzw,a) for a in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))]).T
        warped=self.frame.arch(self.local,goal.palm)[0] @ matrix.T+np.asarray(wrist.position_m)
        raw=(warped-current[self.ids])*self.gain[:,None]
        average=np.zeros((len(self.count),3))
        np.add.at(average,self.alias,raw)
        delta=(average/self.count)[self.alias]
        delta*=np.minimum(1.,MAX_SHIFT_M/np.maximum(magnitude(delta),1e-9))[:,None]
        delta*=safe_scale(current,delta,self.faces,self.ids)
        mats=[np.asarray(bone_map(b,inv).to_3x3()) for b,inv in zip(self.bones,self.inv)]
        jac=np.einsum("vk,kab->vab",self.weights,mats)
        jt=jac.transpose(0,2,1)
        return np.linalg.solve(jt@jac+np.eye(3)*.0001,jt@delta[...,None])[...,0]


class Corrective(PalmCorrective):
    def __init__(self,body,rig,anatomy):
        self.body=body
        if body.data.shape_keys.key_blocks.get(SHAPE):
            raise ValueError("R1 scratch shape already exists")
        from BlackPrince.shoulder21.surface import triangles
        for ob in (body,rig):
            if not np.allclose(np.asarray(ob.matrix_world),np.eye(4),atol=2e-6,rtol=0.):
                raise ValueError("Pinned hand-space calibration changed")
        basis=body.data.shape_keys.reference_key.data
        self.basis=np.empty((len(basis),3),dtype=np.float32)
        basis.foreach_get("co",self.basis.reshape(-1))
        faces=triangles(body)
        self.patches={s:Patch(body,rig,h,self.basis,faces) for s,h in anatomy.hands.items()}
        if np.intersect1d(*(p.ids for p in self.patches.values())).size:
            raise ValueError("Palm supports overlap")
        self.shape=body.shape_key_add(name=SHAPE,from_mix=False)
