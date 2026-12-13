"""Continuous metacarpal and tissue chart over the existing hand carriers."""
import numpy as np

from BlackPrince.hand23.profile import HandAnatomy, HandFrame, HandMotor
from BlackPrince.shoulder21.profile import SIDES, about
from BlackPrince.ues.anatomy import cross, multiply

# Fixed quadrature for the signed transverse arc. The chart is evaluated on
# joints and tissue with the same parameters, including at the centerline.
NODES, WEIGHTS = np.polynomial.legendre.leggauss(6)
NODES = (NODES + 1.) * .5
WEIGHTS = WEIGHTS * .5
WIDTH_M = .038


def smooth(x):
    t = np.clip(x, 0., 1.)
    return t*t*(3.-2.*t)


class ArchFrame(HandFrame):
    def arch(self, points, angles):
        points = np.atleast_2d(points)
        if tuple(angles)==(0.,0.):
            return points.copy(),np.zeros(len(points)),np.zeros(len(points))
        axis,radial,palmar = map(np.asarray,(self.axis,self.radial,self.palmar))
        s,u,v = ((points@b) for b in (axis,radial,palmar))
        # Across the palm a signed arc has a common tangent and continuous
        # curvature. The ulnar side bends more, following the measured arch
        # tendency without assuming metacarpal joints absent from this model.
        k = np.radians(angles[0])/WIDTH_M * smooth((s-.010)/(.76*self.palm_length))
        samples = u[:,None]*NODES
        theta = k[:,None]*(samples-.22*samples**2/WIDTH_M)
        angle = k*(u-.22*u*u/WIDTH_M)
        arc = u*(np.cos(theta)@WEIGHTS)
        lift = u*(np.sin(theta)@WEIGHTS)
        # Transport the normal thickness with the arc, covering both sides.
        arch_u = arc-v*np.sin(angle)
        arch_v = lift+v*np.cos(angle)

        origin = .19*self.palm_length
        run = np.maximum(0.,s-origin)
        k_long = np.radians(angles[1])/(self.palm_length-origin)
        bend = k_long*run
        # Stable circular arc with continuous tangent at the carpal boundary.
        center_s = s-run+run*np.sinc(bend/np.pi)
        center_v = .5*run*bend*np.sinc(bend/(2.*np.pi))**2
        bent_s = center_s - arch_v*np.sin(bend)
        bent_v = center_v + arch_v*np.cos(bend)
        mapped = np.outer(bent_s,axis)+np.outer(arch_u,radial)+np.outer(bent_v,palmar)
        return mapped,np.degrees(angle),np.degrees(bend)

    def palm_bend(self,point,palm,*,side_gain=None):
        warped,across,length = self.arch(point,palm)
        q_across = about(cross(self.radial,self.palmar),float(across[0]))
        q_length = about(self.wrist_axes[0],float(length[0]))
        return tuple(float(v) for v in warped[0]),multiply(q_length,q_across)


class Anatomy(HandAnatomy):
    def __init__(self,body):
        super().__init__(body)
        self.hands={s:ArchFrame(s,body,self.bind) for s in SIDES}


def engine(body):
    return HandMotor(Anatomy(body))
