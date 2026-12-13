"""Bounded oral objectives carried by the existing universal motor."""
from dataclasses import asdict, dataclass
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from BlackPrince.face26.profile import FacialAnatomy, FacialMotor
from BlackPrince.hand23.profile import HandSamples
from BlackPrince.head24.profile import HEAD
from BlackPrince.ues.anatomy import IDENTITY_Q, Segment, Transform
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues1.kinematics import Target, rotation, rotation_vector

GROUPS = {
    "oral.jaw": ("opening", "glide", "lateral"),
    "oral.lips": ("upper_lift", "lower_drop", "seal"),
    "oral.shape": ("rounding", "spread", "lip_reach"),
    "oral.corners": ("left_corner", "right_corner", "press"),
    "oral.tongue": ("extension", "tip", "tongue_side"),
    "oral.tongue_shape": ("body", "curl", None),
}
LABELS = dict(zip((n for row in GROUPS.values() for n in row if n),
                  ("Jaw opening", "Jaw forward / back", "Jaw left / right",
                   "Upper lip raise / lower", "Lower lip drop / raise", "Lip closure",
                   "Lip rounding", "Lip stretch", "Lips outward / inward",
                   "Left mouth corner", "Right mouth corner", "Lip compression",
                   "Tongue extension / retraction", "Tongue tip up / down", "Tongue left / right",
                   "Tongue body raise / lower", "Tongue curvature")))
UNSIGNED = frozenset(("opening", "seal", "rounding", "spread", "press"))
SCALE = .032
SCHEMA = "mk37.ues2.oral_goal/1"


@dataclass(frozen=True)
class OralGoal:
    opening: float = 0.
    glide: float = 0.
    lateral: float = 0.
    upper_lift: float = 0.
    lower_drop: float = 0.
    seal: float = 0.
    rounding: float = 0.
    spread: float = 0.
    lip_reach: float = 0.
    left_corner: float = 0.
    right_corner: float = 0.
    press: float = 0.
    extension: float = 0.
    tip: float = 0.
    tongue_side: float = 0.
    body: float = 0.
    curl: float = 0.

    def __post_init__(self):
        for name, value in asdict(self).items():
            finite_between(value, 0. if name in UNSIGNED else -1., 1.)


@dataclass(frozen=True)
class OralMove:
    goal: OralGoal
    speed: float = .4

    def __post_init__(self):
        if not isinstance(self.goal, OralGoal):
            raise ValueError("Expected a bounded oral goal")
        finite_between(self.speed, .15, .50)

    def to_wire(self):
        return {"schema": SCHEMA, "unit": "normalized", **asdict(self)}

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or set(data) != {"schema", "unit", "goal", "speed"}
                or data["schema"] != SCHEMA or data["unit"] != "normalized"
                or type(data["goal"]) is not dict or set(data["goal"]) != set(LABELS)):
            raise ValueError("Unknown oral objective contract")
        return cls(OralGoal(**data["goal"]), data["speed"])

    def compile(self, extras=()):
        targets = tuple(Target(JointGoal(key, rotation([SCALE * getattr(self.goal, n) if n else 0.
                                                         for n in names])))
                        for key, names in GROUPS.items())
        return HandSamples(uuid4().hex, targets + tuple(extras), self.speed)


def resolve(raw):
    """Use conservative rig-dependent envelopes for combined excursions."""
    actual = dict(raw)
    opening = raw["opening"]
    scale = max(1., abs(raw["glide"]) + abs(raw["lateral"]))
    actual["glide"] *= (1. - .50 * opening) / scale
    actual["lateral"] *= (1. - .70 * opening) / scale
    actual["seal"] *= float(np.clip((.44 - opening) / .16, 0., 1.))
    actual["rounding"] *= 1. - raw["spread"]
    actual["spread"] *= 1. - raw["rounding"]
    clearance = float(np.clip((opening - .10) / .48, 0., 1.)) * (1. - actual["seal"])
    actual["extension"] = min(clearance, raw["extension"])
    for name in ("tip", "body", "curl", "tongue_side"):
        actual[name] *= .18 + .82 * clearance
    return actual


class OralAnatomy(FacialAnatomy):
    def __init__(self, body):
        super().__init__(body)
        markers = {key: Segment(key, key, HEAD, "oral", Transform((0., 0., 0.), IDENTITY_Q),
                                .001, True) for key in GROUPS}
        self.segments = MappingProxyType({**self.segments, **markers})
        self.preview |= frozenset(GROUPS)
        self.bind = self.fk()

    def fk(self, rotations=None):
        carried = super().fk({k: q for k, q in (rotations or {}).items() if k not in GROUPS})
        return MappingProxyType({**carried, **{key: carried[HEAD] for key in GROUPS}})

    def oral_feedback(self, state):
        raw = {}
        for key, names in GROUPS.items():
            values = (v / SCALE for v in rotation_vector(state.joints[key].orientation_xyzw))
            raw.update((name, float(np.clip(v, 0. if name in UNSIGNED else -1., 1.)))
                       for name, v in zip(names, values) if name)
        return {"schema": "mk37.ues2.oral_feedback/1", "revision": state.revision,
                "requested": raw, "effective": resolve(raw)}


class OralMotor(FacialMotor):
    def _curve(self, begin, velocity, acceleration, end, speed):
        curve = super()._curve(begin, velocity, acceleration, end, speed)
        if curve is None:
            return None
        for key, names in GROUPS.items():
            values = curve.p[:, self.kinematics.indices[key]] / SCALE
            for i, name in enumerate(names):
                lo = 0. if not name or name in UNSIGNED else -1.
                hi = 1. if name else 0.
                if values[:, i].min() < lo - 1e-8 or values[:, i].max() > hi + 1e-8:
                    return None
        return curve


def engine(body):
    return OralMotor(OralAnatomy(body))
