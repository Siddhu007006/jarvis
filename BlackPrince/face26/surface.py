"""Compose localized facial actions and UES-2.5 lids into one scratch shape."""
import numpy as np

from BlackPrince.arm22.surface import safe_scale
from BlackPrince.eye25.profile import EYES
from BlackPrince.eye25.surface import OcularSurface, smooth
from BlackPrince.face26.profile import LABELS, SIDES
from BlackPrince.shoulder21.surface import triangles

KEY = "UES-2.6 composed face and lids"
MAX_FACE_M = .0035


def patch(u,z,uc,zc,uw,zw):
    return smooth(1.-np.abs((u-uc)/uw))*smooth(1.-np.abs((z-zc)/zw))


def fields(body,basis,side):
    """Compute continuous displacement fields in the pinned source bind coordinates."""
    s=1. if side=="left" else -1.
    x,y,z=basis.T
    u=s*x
    gm={g.index:g.name for g in body.vertex_groups}
    excluded=np.array([any(gm[g.group] in {"eyeR_L","eyeR_R","tongue"} and g.weight>.05
                           for g in v.groups) for v in body.data.vertices])
    region=smooth(u/.011)*smooth((-.047-y)/.020)*smooth((z-1.520)/.011)
    region*=~excluded

    def footprint(uc,zc,uw,zw):
        return patch(u,z,uc,zc,uw,zw)*region

    def vector(mask,v):
        return mask[:,None]*np.asarray(v)*.001

    blocks=body.data.shape_keys.key_blocks
    name="びっくり眉L" if s>0 else "びっくり眉R"
    authored=np.asarray([tuple(v.co) for v in blocks[name].data])-basis
    # Carry a small portion of the measured brow delta plus neighboring skin.
    # The source brow strips and forehead share one smooth control footprint.
    arch_in=footprint(.021,1.584,.034,.042)
    arch_out=footprint(.046,1.585,.035,.038)
    blend=smooth((u-.023)/.028)
    local_brow=authored*(footprint(.032,1.586,.067,.050)*.30)[:,None]
    lower=footprint(.029,1.586,.047,.027)
    bridge=footprint(.008,1.551,.022,.018)
    cheek=footprint(.046,1.539,.039,.032)
    rim=footprint(.036,1.556,.033,.023)
    return {
        "inner_raise":vector(arch_in,(.10*s,-.20,3.15))+local_brow*(1.-blend[:,None]),
        "outer_raise":vector(arch_out,(.43*s,-.16,3.07))+local_brow*blend[:,None],
        "brow_lower":vector(lower,(-.33*s,-.25,-3.0)),
        "brow_draw":vector(lower,(-2.8*s,-.28,-.65)),
        "cheek_raise":vector(cheek,(-.50*s,-1.05,3.1)),
        "orbital_tighten":vector(rim,(-.8*s,-.52,0.))
                           +np.column_stack((0.*rim,0.*rim,np.clip((1.555-z)/.009,-1.,1.)*rim*.0026)),
        "cheek_compress":vector(cheek,(-.53*s,2.5,.70)),
        "cheek_lateral":vector(cheek,(2.7*s,.25,.15)),
        "nose_wrinkle":vector(bridge,(-.48*s,-1.26,1.88)),
    }


class FacialSurface:
    def __init__(self,skin):
        self.skin=skin
        keys=skin.data.shape_keys.key_blocks
        if KEY in keys:
            raise ValueError("Facial surface already has an owner")
        self.basis=np.asarray([tuple(v.co) for v in keys[0].data],dtype=np.float32)
        lids=OcularSurface(skin)
        try:
            self.lids=np.asarray([np.asarray([tuple(v.co) for v in k.data])-self.basis for k in lids.keys])
        finally:
            lids.close()
        table={s:fields(skin,self.basis,s) for s in SIDES}
        self.support={s:{k:int((np.linalg.norm(a,axis=1)>1e-5).sum()) for k,a in f.items()} for s,f in table.items()}
        self.ids=np.flatnonzero(np.any([np.linalg.norm(a,axis=1)>1e-9 for side in table.values()
                                      for a in side.values()],axis=0))
        self.fields=np.array([[table[s][k][self.ids] for k in LABELS] for s in SIDES],dtype=np.float32)
        self.faces=triangles(skin)
        self.faces=self.faces[np.isin(self.faces,self.ids).any(axis=1)]
        self.key=skin.shape_key_add(name=KEY,from_mix=False)
        self.key.value=0.
        self.corrective=True
        self.applied_max_mm=0.
        self.scale=1.
        self._last=None

    def compose(self,activations,closures):
        weights=np.asarray([[activations[s][k] for k in LABELS] for s in SIDES],dtype=np.float32)
        lid_points=self.basis+np.einsum("s,sij->ij",closures,self.lids)
        face=np.einsum("sk,skij->ij",weights,self.fields)
        self.scale=1.
        if self.corrective and np.any(weights):
            x,_,z=self.basis[self.ids].T
            orbital=smooth(1.-abs((z-1.554)/.023))
            closure=np.where(x>0,closures[0],closures[1])
            face*= (1.-.55*orbital*closure)[:,None]
            length=np.linalg.norm(face,axis=1)
            face*=np.minimum(1.,MAX_FACE_M/np.maximum(length,1e-8))[:,None]
            self.scale=safe_scale(lid_points,face,self.faces,self.ids)
            face*=self.scale
        self.applied_max_mm=float(1000.*np.linalg.norm(face,axis=1).max(initial=0.))
        lid_points[self.ids]+=face
        return lid_points

    def update(self,motor):
        model,state=motor.kinematics.anatomy,motor.state
        _,active=model.facial_channels(state)
        eyes,_=model.channels(state)
        closures=tuple(eyes[k][2] for k in EYES)
        track=(tuple(v for fields in active.values() for v in fields.values()),closures,self.corrective)
        if track==self._last:
            return
        if not any(track[0]) and not any(closures):
            self.key.value=0.
            self.applied_max_mm=0.
            self.scale=1.
        else:
            points=self.compose(active,closures)
            self.key.data.foreach_set("co",np.asarray(points,dtype=np.float32).ravel())
            self.key.value=1.
        self._last=track

    def close(self):
        if self.key is not None:
            self.skin.shape_key_remove(self.key)
            self.key=None
