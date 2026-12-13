"""Landmark-driven brow and cheek articulation with a localized lid transition."""
from pathlib import Path

import numpy as np

from BlackPrince.arm22.surface import safe_scale
from BlackPrince.eye25.surface import smooth
from BlackPrince.face26.profile import LABELS,SIDES
from BlackPrince.face26r1.surface import CalibratedSurface
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.publication import read

BINDING=Path(__file__).resolve().parents[1]/"staging/UES-2.6-R2/verification/audit.json"
BROWS=("inner_raise","outer_raise","brow_lower","brow_draw")
CHEEKS=("cheek_raise","cheek_compress")
DIRECTIONS={"inner_raise":(2,1),"outer_raise":(2,1),"brow_lower":(2,-1),
            "brow_draw":(0,-1),"cheek_raise":(2,1),"cheek_compress":(0,-1)}


def plateau(a,start,lo,hi,end):
    return smooth((a-start)/(lo-start))*smooth((end-a)/(end-hi))


def brow_fields(basis,strip,sign,neutral_skin):
    """Build arch transport from the actual textured eyebrow island coordinates."""
    u,y,z=basis[:,0]*sign,basis[:,1],basis[:,2]
    order=np.argsort(u[strip],kind="stable")
    ids=strip[order]
    ux=np.linspace(u[ids[0]],u[ids[-1]],9)
    # Smooth both edges of the narrow strip into one height profile.
    rail=np.array([np.median(z[ids[np.argsort(abs(u[ids]-k))[:6]]]) for k in ux])
    height=np.interp(u,ux,rail)
    travel=(u-ux[0])/(ux[-1]-ux[0])
    usual=(smooth((u-.005)/.011)*smooth((.086-u)/.014)
           *plateau(z-height,-.021,-.005,.006,.029)*smooth((-.058-y)/.019)*neutral_skin)
    usual[strip]=1.
    medial=1.-smooth((travel-.27)/.69)
    lateral=smooth((travel-.04)/.69)
    result={}
    modes={
        "inner_raise":(.0017,.0070*medial,-.00075),
        "outer_raise":(.0011,.0066*lateral,-.00042),
        "brow_lower":(-.00030,-(.0045+.0021*medial),.00045),
        "brow_draw":(-.0060*(.58+.42*medial),-.00170*medial,.00025),
    }
    for name,(dx,dz,dy) in modes.items():
        field=usual[:,None]*np.column_stack((np.full(len(z),dx)*sign,
                np.full(len(z),dy),np.broadcast_to(dz,(len(z),))))
        if name in ("inner_raise","outer_raise"):
            gain=medial if name=="inner_raise" else lateral
            field[:,:2]*=(.12+.88*gain)[:,None]
        result[name]=field
    return result


def cheek_fields(basis,sign,neutral_skin):
    """Transport the malar plateau and blend toward the jaw and lower orbital rim."""
    x,y,z=basis.T
    u=x*sign
    skin=plateau(u,.009,.030,.063,.087)*plateau(z,1.520,1.529,1.543,1.566)
    skin*=smooth((-.048-y)/.017)*neutral_skin
    # Lift the cheek as a region. Keep the eye shell independent, retaining the
    # transition into the lower orbital margin through the vertical falloff.
    t=plateau(z,1.520,1.534,1.545,1.564)
    raised=skin[:,None]*np.column_stack(((-.0015+.0005*t)*sign,-.0015*t,.0047+.0016*t))
    # Compress by taking the two sides of the visible cheek inward in profile
    # and laterally. The broad plateau prevents a point-like dent.
    profile=smooth((u-.028)/.035)
    compressed=skin[:,None]*np.column_stack(((-.0033-.0016*profile)*sign,
                                             .0023+.0018*profile,.0011-.0010*t))
    return {"cheek_raise":raised,"cheek_compress":compressed}


def baked_transition(basis,island,edges,source,anchors,sign):
    """Relax the source donor's localized displacement gradient with pinned attachments."""
    x,y,z=basis.T
    u=x*sign
    falloff=plateau(u,.012,.022,.061,.079)*plateau(z,1.543,1.556,1.581,1.604)
    falloff*=smooth((-.047-y)/.022)
    mask=np.zeros(len(basis),dtype=bool)
    mask[island]=True
    support=np.flatnonzero(mask&(falloff>.02))
    attachment=basis[anchors]
    near=np.linalg.norm(basis[support,None,:]-attachment[None,:,:],axis=2).min(axis=1)
    # Preserve unchanged rim/lash duplicates and a narrow surrounding band.
    free_weights=falloff[support]*smooth((near-.0011)/.0032)
    free={int(i):f for i,f in zip(support,free_weights) if f>.01}
    adjacent={i:[] for i in free}
    for a,b in edges:
        if a in adjacent and mask[b]:
            adjacent[a].append(b)
        if b in adjacent and mask[a]:
            adjacent[b].append(a)
    target=source.copy()
    idx=np.array(list(adjacent),dtype=int)
    max_degree=max(map(len,adjacent.values()),default=0)
    neighbours=np.zeros((len(idx),max_degree),dtype=int)
    weights=np.zeros((len(idx),max_degree))
    for j,(vertex,ns) in enumerate(adjacent.items()):
        if ns:
            d=np.linalg.norm(basis[ns]-basis[vertex],axis=1)
            w=1./np.maximum(d,.0014)
            neighbours[j,:len(ns)]=ns
            weights[j,:len(ns)]=w/w.sum()
        elif max_degree:
            neighbours[j,0]=vertex
            weights[j,0]=1.
    strength=np.array([free[i] for i in idx])[:,None]
    for _ in range(24):
        mean=np.einsum("ij,ijk->ik",weights,target[neighbours])
        target[idx]=strength*mean+(1.-strength)*source[idx]
    # The visible pinch was traced to this skin island by front-camera rays.
    # Transport depth along a fitted neutral orbital arc as the skin moves
    # down, retaining its local depth residual and pinned lid/lash boundaries.
    def design(u,z):
        a,b=(u-.044)/.04,(z-1.585)/.036
        return np.column_stack((np.ones_like(a),a,b,a*a,a*b,b*b))

    sample=mask&(u>.014)&(u<.076)&(z>1.568)&(z<1.615)&(y<-.066)
    coef=np.linalg.lstsq(design(u[sample],z[sample]),y[sample],rcond=None)[0]
    target_depth=(design(u[idx]+sign*target[idx,0],z[idx]+target[idx,2])
                  -design(u[idx],z[idx]))@coef
    blend=.90*strength[:,0]*smooth((z[idx]-1.562)/.014)
    target[idx,1]=(1.-blend)*target[idx,1]+blend*np.clip(target_depth,-.006,.006)
    return target,idx


class ReconstructedSurface(CalibratedSurface):
    """One scratch shape consumes committed face, eye and eyelid objectives."""
    def __init__(self,skin):
        super().__init__(skin)
        try:
            data=read(BINDING)
            self.brow_ids={s:np.array(data["regions"][s]["brow"],dtype=int) for s in SIDES}
            if any(len(a)!=46 for a in self.brow_ids.values()):
                raise ValueError("Expected the two pinned eyebrow islands")
            self.cheek_ids={s:np.array(data["regions"][s]["cheek"],dtype=int) for s in SIDES}
            avoid=np.zeros(len(self.basis),dtype=bool)
            for s in SIDES:
                avoid[data["eyes"][s]]=True
            edges=[tuple(e.vertices) for e in skin.data.edges]
            main=max(data["islands"],key=lambda q:q["size"])["ids"]
            self.lid_source=self.lids.copy()
            self.show_source_lid=True
            self.lid_support={}
            raw=np.zeros((2,len(LABELS),len(self.basis),3),dtype=np.float32)
            raw[:,:,self.ids,:]=self.fields
            for i,s in enumerate(SIDES):
                sign=(1.,-1.)[i]
                brow=brow_fields(self.basis,self.brow_ids[s],sign,~avoid)
                cheek=cheek_fields(self.basis,sign,~avoid)
                for name,field in {**brow,**cheek}.items():
                    raw[i,list(LABELS).index(name)]=field
                # 144-vertex lash band and the adjacent mapped detached detail
                # islands pin the upper eyelid transition in the source topology.
                anchors=[k for region in data["islands"] if sign*region["centre"][0]>.018
                         and region["size"] in (144,21,5)
                         and region["donor_offsets"][("ウインク1L","ウインク1R")[i]]["peak_mm"]>10.
                         for k in region["ids"]]
                self.lids[i],self.lid_support[s]=baked_transition(self.basis,np.asarray(main),edges,
                        self.lid_source[i],anchors,sign)
            self.ids=np.flatnonzero(np.any(abs(raw)>1e-10,axis=(0,1,3)))
            self.fields=raw[:,:,self.ids,:]
            full=triangles(skin)
            self.faces=full[np.isin(full,self.ids).any(axis=1)]
            x,_,z=self.basis[self.ids].T
            self.budget_m=.0066+.0019*smooth((z-1.575)/.025)
            self.lid_protection=.64*plateau(abs(x),.011,.021,.067,.082)*plateau(z,1.541,1.552,1.582,1.598)
            self.r2_brow_support=np.isin(self.ids,np.concatenate(list(self.brow_ids.values())))
        except BaseException:
            self.close()
            raise

    def compose(self,activations,closures):
        weights=np.asarray([[activations[side][k] for k in LABELS] for side in SIDES],dtype=np.float32)
        if self.neutral_preview:
            weights.fill(0.)
        lids=self.lid_source if self.show_source_lid else self.lids
        lid_points=self.basis+np.einsum("s,sij->ij",closures,lids)
        face=np.einsum("sk,skij->ij",weights,self.fields)
        self.scale=1.
        if self.corrective and np.any(weights):
            x=self.basis[self.ids,0]
            closure=np.where(x>0,closures[0],closures[1])
            face*= (1.-self.lid_protection*closure)[:,None]
            board=np.linalg.norm(face,axis=1)
            face*=np.minimum(1.,self.budget_m/np.maximum(board,1e-8))[:,None]
            # The brow is an independent ribbon. Preserve its coherent lift
            # when unrelated triangles in the eyelid need a local strain cap.
            self.scale=safe_scale(lid_points,face,self.faces,self.ids)
            face[~self.r2_brow_support]*=self.scale
        travel=np.linalg.norm(face,axis=1)*1000.
        x=self.basis[self.ids,0]
        self.per_side_mm={s:float(travel[m].max(initial=0.)) for s,m in zip(SIDES,(x>0,x<0))}
        self.applied_max_mm=float(travel.max(initial=0.))
        lid_points[self.ids]+=face
        return lid_points
