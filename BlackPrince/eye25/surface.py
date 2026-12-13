"""Map the committed eyelid channels onto the source's authored lid deltas."""
import numpy as np

from BlackPrince.eye25.profile import EYES

KEYS = ("ウインク1L","ウインク1R")
PREFIX = "UES-2.5 eyelid "


def smooth(x):
    x = np.clip(x,0.,1.)
    return x*x*(3.-2.*x)


class OcularSurface:
    def __init__(self,skin):
        self.skin = skin
        keys = skin.data.shape_keys.key_blocks
        self.keys = []
        if any(PREFIX+s in keys for s in ("left","right")):
            raise ValueError("Eyelid deformation already has an owner")
        source = [keys[k] for k in KEYS]
        basis = np.asarray([tuple(v.co) for v in keys[0].data],dtype=np.float32)
        self.support = {}
        try:
            for sign,side,original in zip((1.,-1.),("left","right"),source):
                xyz = np.asarray([tuple(v.co) for v in original.data],dtype=np.float32)
                x,y,z = basis.T
                # Keep the authored lid and lashes. Fade near the nose, cheek,
                # eyebrow and outside the orbit to avoid unrelated expressions.
                mask = (smooth((sign*x-.008)/.011)*smooth((.073-sign*x)/.012)
                        *smooth((z-1.512)/.013)*smooth((1.608-z)/.013)
                        *smooth((-.047-y)/.016))
                delta = (xyz-basis)*mask[:,None]
                self.support[side] = np.flatnonzero(np.linalg.norm(delta,axis=1)>1e-5)
                key = skin.shape_key_add(name=PREFIX+side,from_mix=False)
                self.keys.append(key)
                key.data.foreach_set("co",(basis+delta).ravel())
                key.value = 0.
        except BaseException:
            self.close()
            raise

    def update(self,motor):
        model = motor.kinematics.anatomy
        values,_ = model.channels(motor.state)
        for eye,key in zip(EYES,self.keys):
            key.value = values[eye][2]

    def close(self):
        while self.keys:
            self.skin.shape_key_remove(self.keys.pop())
