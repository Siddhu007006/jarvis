"""One facial scratch shape for ocular, facial and oral deformation."""
from collections import Counter
from pathlib import Path

import numpy as np

from BlackPrince.eye25.profile import EYES
from BlackPrince.eye25.surface import smooth
from BlackPrince.face26r2.surface import ReconstructedSurface, plateau
from BlackPrince.ues.publication import read

BINDING = Path(__file__).resolve().parents[1] / "staging/UES-2.7/verification/landmarks.json"
# Character-local midpoint of the approximated condylar axis, in metres.
HINGE = np.asarray((0., -.035, 1.521))
ANGLE = np.deg2rad(12.)


def jaw(points, opening, glide=0., lateral=0.):
    """Apply mandibular pitch and progressively coupled anterior translation."""
    angle, yaw = ANGLE * opening, -.039 * lateral
    co, si = np.cos(angle), np.sin(angle)
    c, s = np.cos(yaw), np.sin(yaw)
    x, y, z = (points - HINGE).T
    y, z = co * y - si * z, si * y + co * z
    return np.column_stack((c*x - s*y + .003*lateral, s*x + c*y - .004*glide
                            - .003*opening**1.4, z - .0008*opening)) + HINGE


def vectors(key):
    return np.array([tuple(v.co) for v in key.data])


class OralSurface(ReconstructedSurface):
    def __init__(self, skin):
        super().__init__(skin)
        try:
            binding = read(BINDING)
            self.parts = {name: np.asarray(ids) for name, ids in binding["parts"].items()}
            self.pairs = np.asarray(binding["seam_pairs"], dtype=float)[:, :2].astype(int)
            self.tongue = np.concatenate([self.parts[name] for name in ("tongue_support", "tongue_surface")])
            self.local = np.unique(np.concatenate([v for k, v in self.parts.items() if k != "neck_ring"]))
            x, y, z = self.basis[self.local].T
            self.positions = self.basis[self.local].astype(float)
            index = {k: i for i, k in enumerate(self.local)}
            self.part = {name: np.asarray([index[k] for k in ids]) for name, ids in self.parts.items()
                         if name != "neck_ring"}
            self.seam = np.vectorize(index.__getitem__)(self.pairs)
            keys = skin.data.shape_keys.key_blocks
            donor = vectors(keys["大開口"])[self.local] - self.positions
            self.tongue_donor = vectors(keys["舌出し大"])[self.tongue] - self.basis[self.tongue]
            self.speech_skin = np.isin(self.local, np.concatenate([self.parts[k]
                                     for k in ("face", "upper_lip", "lower_lip")]))
            self.hinge_blend = smooth((1.506 - z) / .020) * smooth((-.027 - y)/.044)
            self.hinge_blend[self.part["cavity"]] = smooth((1.503-z[self.part["cavity"]])/.016)
            lower, upper = self.part["lower_teeth"], self.part["upper_teeth"]
            self.hinge_blend[upper] = 0.
            self.hinge_blend[lower] = 1.
            rigid = jaw(self.positions, 1.) - self.positions
            self.corrective_open = donor - self.hinge_blend[:, None] * rigid
            self.corrective_open[lower] = 0.
            self.corrective_open[upper] = 0.
            t = self.part["tongue_support"].tolist() + self.part["tongue_surface"].tolist()
            self.corrective_open[t] = 0.
            self.lips = (smooth((.036 - abs(x))/.013) * smooth((-.081-y)/.014)
                         * plateau(z, 1.472, 1.486, 1.506, 1.520) * self.speech_skin)
            self.seal_support = (smooth((.032 - abs(x))/.013) * smooth((-.072-y)/.016)
                                 * plateau(z, 1.471, 1.487, 1.502, 1.518)
                                 * (self.speech_skin | np.isin(self.local,self.parts["cavity"])))
            self.upper_lift = self.lips * smooth((z-1.492)/.008)
            self.lower_drop = self.lips * smooth((1.498-z)/.008)
            self.upper_lift[self.part["lower_lip"]] = 0.
            self.lower_drop[self.part["upper_lip"]] = 0.
            self.corners = self.lips * plateau(abs(x), .007, .017, .027, .035)
            self.corner_side = x > 0
            span = self.positions[self.seam]
            self.seal_weights = tuple(self._seam_field(s, span[:, i, :]) for i, s in
                                      enumerate(("upper_lip", "lower_lip")))
            edges = Counter(tuple(sorted(e)) for poly in skin.data.polygons for e in poly.edge_keys)
            cavity = set(self.parts["cavity"])
            self.cavity_boundary_edges = sum(n == 1 and a in cavity and b in cavity
                                             for (a,b),n in edges.items())
            self.neutral_oral = False
            self.metrics = {}
        except BaseException:
            self.close()
            raise

    def _seam_field(self, part, points):
        distance = np.linalg.norm(self.positions[:, None, :] - points[None, :, :], axis=2)
        ids = self.part[part]
        eligible = np.zeros(len(self.local))
        eligible[ids] = 1.
        # Propagate to lip vertices near the pin. Leave separate teeth and visible skin fixed.
        weight = (1. - smooth(distance/.0044)) * eligible[:, None]
        weight /= np.maximum(1., weight.sum(axis=1, keepdims=True))
        return weight

    def delta(self, a):
        p = self.positions
        opening = a["opening"]
        shift = (jaw(p, opening, a["glide"], a["lateral"]) - p) * self.hinge_blend[:, None]
        shift += opening * self.corrective_open
        # Closing lips also carries the visible surround back toward the
        # source lip line. Moving only the inner seam leaves two dark edges.
        shift *= (1. - a["seal"] * self.seal_support)[:, None]
        x = p[:, 0]
        shift[:, 0] += x*self.lips*(.20*a["spread"] - .28*a["rounding"])
        shift[:, 1] -= self.lips*(.0040*a["rounding"]+.004*a["lip_reach"]-.0011*a["press"])
        shift[:, 2] += .0047*(self.upper_lift*a["upper_lift"] - self.lower_drop*a["lower_drop"])
        shift[:, 2] += .0042*self.corners*np.where(self.corner_side,a["left_corner"],a["right_corner"])
        shift[:, 2] += .0013*a["press"]*(self.lower_drop-self.upper_lift)

        t = self.basis[self.tongue]
        length = max(.001, float(np.ptp(t[:, 1])))
        progress = np.clip((t[:, 1].max()-t[:, 1])/length,0.,1.)
        tip = progress**2
        body = 4.*progress*(1.-progress)
        reach = max(0., a["extension"])
        local = t + reach * self.tongue_donor * (.91,.91,.29)
        local[:, 1] -= .004 * min(0., a["extension"]) * progress
        local[:, 0] += .004 * a["tongue_side"] * tip
        local[:, 2] += .004*a["tip"]*tip + .003*a["body"]*body + .003*a["curl"]*tip*(2.*progress-1.)
        local[:, 2] += .006 * reach * tip
        index = np.concatenate((self.part["tongue_support"], self.part["tongue_surface"]))
        posed_tongue = jaw(local, opening, a["glide"], a["lateral"])
        if reach:
            # Align the protruding tip with the actual opening. The rear
            # attachment follows the mandible while the tongue bends forward.
            centre = self.seam[len(self.seam)//2]
            aperture = p[centre] + shift[centre]
            front = posed_tongue[:,1].argmin()
            correction = aperture[:,2].mean() - .0008 - posed_tongue[front,2]
            posed_tongue[:,2] += np.clip(correction,-.008,.013) * smooth((reach-.12)/.65) * progress**1.5
        shift[index] = posed_tongue - t

        if a["seal"]:
            posed = p + shift
            half = (posed[self.seam[:, 1]] - posed[self.seam[:, 0]]) * (.5 * a["seal"])
            shift += self.seal_weights[0] @ half - self.seal_weights[1] @ half
            for i, sign in ((0,1.), (1,-1.)):
                shift[self.seam[:, i]] = posed[self.seam[:, i]] - p[self.seam[:, i]] + sign*half
        return shift

    def measure(self, points):
        upper, lower = self.pairs.T
        gap = np.linalg.norm(points[upper]-points[lower], axis=1)*1000.
        centre = len(gap)//2
        def movement(name):
            ids = self.parts[name]
            return (1000.*np.mean(points[ids] - self.basis[ids], axis=0)).tolist()
        tongue = points[self.tongue]
        return {"centre_lip_gap_mm": float(gap[centre]), "seam_max_mm": float(gap.max()),
                "seam_pair_count": int(len(gap)), "upper_teeth_xyz_mm": movement("upper_teeth"),
                "lower_teeth_xyz_mm": movement("lower_teeth"), "upper_lip_xyz_mm": movement("upper_lip"),
                "lower_lip_xyz_mm": movement("lower_lip"), "tongue_xyz_mm": (1000.*np.mean(tongue -
                    self.basis[self.tongue],axis=0)).tolist(),
                "tongue_front_y_mm": float(1000.*tongue[:,1].min()),
                "cavity_boundary_edges": self.cavity_boundary_edges}

    def update(self, motor):
        model, state = motor.kinematics.anatomy, motor.state
        _, face = model.facial_channels(state)
        eyes, _ = model.channels(state)
        closures = tuple(eyes[k][2] for k in EYES)
        oral = model.oral_feedback(state)["effective"]
        values = tuple(v for fields in face.values() for v in fields.values())
        track = (values, closures, tuple(oral.values()), self.neutral_oral)
        if track == self._last:
            return
        points = self.compose(face, closures) if any(values) or any(closures) else self.basis.copy()
        if not self.neutral_oral and any(oral.values()):
            points[self.local] += self.delta(oral)
        self.metrics = self.measure(points)
        active = any(values) or any(closures) or (not self.neutral_oral and any(oral.values()))
        if active:
            self.key.data.foreach_set("co", points.astype(np.float32, copy=False).ravel())
        self.key.value = float(active)
        self._last = track
