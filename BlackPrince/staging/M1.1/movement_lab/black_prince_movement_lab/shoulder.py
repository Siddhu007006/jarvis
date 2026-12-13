"""Local pose-dependent inverse-skinning residual on the matched armhole rim."""
import bpy
import numpy as np

from .motion import PAIRS, SIDES, readco, smooth

NAME = "M1_1_Armhole_Residual"
SUPPORT = {"L": (4341, 4148), "R": (4551, 4379)}
# Exposure limits for the existing ten vertices, not a new change to bind geometry.
MAX_DELTA_M = .012
DEAD_ZONE_M = .00035


class ArmholeResidual:
    def __init__(self, motion):
        self.motion = motion
        self.key = motion.block[NAME]
        self.basis = motion.body.data.shape_keys.reference_key.data

    def reset(self):
        self.key.value = 0.0

    def evaluate(self):
        self.reset()
        bpy.context.view_layer.update()
        m = self.motion
        graph = bpy.context.evaluated_depsgraph_get()
        b = readco(m.body.evaluated_get(graph).data.vertices)
        cloth = readco(m.cloth.evaluated_get(graph).data.vertices)
        report = {}
        for side in SIDES:
            bone = m.bones[f"arm_Upper_{side}"]
            lift = (bone.tail-bone.head).normalized().z
            # Smoothly enable in the measured region; leave lowered/neutral arms alone.
            weight = smooth((lift-.22)/.52)
            pairs = PAIRS[side][:3]
            gaps = [cloth[j] - b[i] for i,j in pairs]
            offsets = [np.asarray(g) for g in gaps]
            # Adjacent inner support moves a fraction of the rim, without touching the contour or garment.
            offsets.extend((.19*offsets[1] + .11*offsets[2], .20*offsets[2]))
            max_delta = 0.0
            for index, gap in zip([i for i,_ in pairs]+list(SUPPORT[side]), offsets):
                length = float(np.linalg.norm(gap))
                desired = gap * (weight * max(0., 1-DEAD_ZONE_M/max(1e-12,length)))
                skin = sum((w*np.asarray((bone.matrix@rest).to_3x3()) for bone,rest,w in m.skin[index]), np.zeros((3,3)))
                bind = np.linalg.lstsq(skin,desired,rcond=.08)[0]
                magnitude = float(np.linalg.norm(bind))
                delta = bind * min(1., MAX_DELTA_M/max(1e-12,magnitude))
                self.key.data[index].co = tuple(np.asarray(self.basis[index].co)+delta)
                max_delta = max(max_delta,float(np.linalg.norm(delta)))
            report[side] = round(max_delta*1000, 4)
        self.key.value = 1.0
        bpy.context.view_layer.update()
        return report
