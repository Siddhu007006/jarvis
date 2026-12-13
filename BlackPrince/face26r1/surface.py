"""Use localized range calibration and regional composition in the existing face key."""
import numpy as np

from BlackPrince.arm22.surface import safe_scale
from BlackPrince.eye25.surface import smooth
from BlackPrince.face26.profile import LABELS,SIDES
from BlackPrince.face26.surface import FacialSurface
from BlackPrince.face26r1.ranges import MAXIMA_MM,calibrate_delta


def calibrated_fields(surface):
    """Keep the known supports while changing direction or falloff where needed."""
    x,_,z=surface.basis[surface.ids].T
    result=surface.fields.copy()
    for side,sign in enumerate((1.,-1.)):
        u=sign*x
        eye_center=np.array((sign*.038,-.082,1.555),dtype=np.float32)
        radial=np.linalg.norm(surface.basis[surface.ids]-eye_center,axis=1)
        outer_eye=smooth((radial-.006)/.017)
        for i,name in enumerate(LABELS):
            field=result[side,i].copy()
            if name in ("cheek_raise","cheek_compress","cheek_lateral"):
                # Place additional midface travel below the painted lower rim.
                weight=(.68+.32*outer_eye)*(.82+.18*smooth((1.549-z)/.018))
                field*=weight[:,None]
            elif name=="orbital_tighten":
                # Reduce depth near the eye shell and favor motion along the rim.
                field[:,1]*=.72+.28*outer_eye
            elif name=="brow_draw":
                # Keep convergence away from the glabella boundary.
                field[:,0]*=.75+.25*smooth((u-.010)/.016)
            elif name=="nose_wrinkle":
                # A small, predominantly vertical bridge crease rather than alar flare.
                field[:,1]*=.80
            result[side,i]=calibrate_delta(field,MAXIMA_MM[name])
    return result


class CalibratedSurface(FacialSurface):
    def __init__(self,skin):
        super().__init__(skin)
        try:
            self.fields=calibrated_fields(self)
            self.neutral_preview=False
            self.per_side_mm=dict.fromkeys(SIDES,0.)
            x,_,z=self.basis[self.ids].T
            high=smooth((z-1.562)/.020)
            glabella=smooth((.025-np.abs(x))/.020)*smooth((1.571-z)/.024)
            self.budget_m=.00445+.00055*high-.00165*glabella
            rim=smooth(1.-abs((z-1.554)/.022))
            self.lid_protection=.50*rim*smooth((abs(x)-.010)/.019)
        except BaseException:
            self.close()
            raise

    def preview(self,enabled):
        self.neutral_preview=enabled
        self._last=None

    def update(self,motor):
        super().update(motor)
        if self.applied_max_mm==0.:
            self.per_side_mm=dict.fromkeys(SIDES,0.)

    def compose(self,activations,closures):
        weights=np.asarray([[activations[side][k] for k in LABELS] for side in SIDES],dtype=np.float32)
        if self.neutral_preview:
            weights.fill(0.)
        lid_points=self.basis+np.einsum("s,sij->ij",closures,self.lids)
        face=np.einsum("sk,skij->ij",weights,self.fields)
        self.scale=1.
        if self.corrective and np.any(weights):
            x=self.basis[self.ids,0]
            closure=np.where(x>0,closures[0],closures[1])
            face*=(1.-self.lid_protection*closure)[:,None]
            length=np.linalg.norm(face,axis=1)
            face*=np.minimum(1.,self.budget_m/np.maximum(length,1e-8))[:,None]
            self.scale=safe_scale(lid_points,face,self.faces,self.ids)
            face*=self.scale
        travel=np.linalg.norm(face,axis=1)*1000.
        signed_x=self.basis[self.ids,0]
        self.per_side_mm={s:float(travel[mask].max(initial=0)) for s,mask in
                         zip(SIDES,(signed_x>0,signed_x<0))}
        self.applied_max_mm=float(travel.max(initial=0))
        lid_points[self.ids]+=face
        return lid_points
