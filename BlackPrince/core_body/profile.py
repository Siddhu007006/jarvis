"""Core-body goals resolved in the existing cervical, oral and hair motor."""
from dataclasses import asdict, dataclass
from math import radians
from types import MappingProxyType

import numpy as np

from BlackPrince.hair28.dynamics import HairAnatomy, HairMotor, HairPhysics, OUT, Settings
from BlackPrince.head24.profile import CHEST, CervicalMove
from BlackPrince.oral27.profile import OralMotor
from BlackPrince.hand23.profile import HandSamples
from BlackPrince.ues.anatomy import IDENTITY_Q, Segment, Transform, inverse, multiply, rotate, sub, vector
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues.publication import read
from BlackPrince.ues1.kinematics import Target, rotation, rotation_vector

SCHEMA = "mk37.ues2.core_body_goal/1"
BREATH = "body.core.breath"
AXIS_SCALE = .060
# Conservative rig diagnostic bounds, not a human anatomical range specification.
CHARTS = {
    "joint.spine": ((13., 12., 9.), ((-1., 0., 0.), (0., 0., 1.), (0., -1., 0.))),
    "joint.hips": ((10., 12., 8.), ((-1., 0., 0.), (0., 0., 1.), (0., -1., 0.))),
    # Hip channels are flexion, abduction and axial rotation in that order.
    "joint.left_upper_leg": ((18., 12., 15.), ((-1., 0., 0.), (0., -1., 0.), (0., 0., -1.))),
    "joint.right_upper_leg": ((18., 12., 15.), ((-1., 0., 0.), (0., 1., 0.), (0., 0., 1.))),
}
CARRIERS = frozenset((*CHARTS, BREATH))
ZERO = (0., 0., 0.)


def _normalize(name, value):
    angles = np.asarray(vector(value, 3))
    scaled = angles / CHARTS[name][0]
    if np.linalg.norm(scaled) > 1. + 1.e-9:
        raise ValueError(f"{name} exceeds its combined diagnostic rotation range.")
    return scaled


@dataclass(frozen=True)
class CoreGoal:
    chest_deg: tuple = ZERO
    spine_deg: tuple = ZERO
    pelvis_deg: tuple = ZERO
    left_hip_deg: tuple = ZERO
    right_hip_deg: tuple = ZERO
    breath: float = 0.

    def __post_init__(self):
        CervicalMove(chest_deg=self.chest_deg)
        for key, value in zip(CHARTS, (self.spine_deg, self.pelvis_deg, self.left_hip_deg, self.right_hip_deg)):
            _normalize(key, value)
        finite_between(self.breath, 0., 1.)

    def to_wire(self):
        return {"schema": SCHEMA, **asdict(self)}

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or data.get("schema") != SCHEMA
                or data.keys() != {"schema", *cls.__dataclass_fields__}):
            raise ValueError("Unsupported core-body objective.")
        return cls(**{k: tuple(v) if isinstance(v, list) else v for k, v in data.items() if k != "schema"})

    def compile(self, *, neck_deg=None, head_deg=None, speed=.35, extras=()):
        batch = CervicalMove(neck_deg, head_deg, self.chest_deg, speed).compile(extras)
        goals = tuple(Target(JointGoal(key, rotation(AXIS_SCALE * _normalize(key, value))))
                      for key, value in zip(CHARTS, (self.spine_deg, self.pelvis_deg, self.left_hip_deg,
                                                   self.right_hip_deg)))
        breath = Target(JointGoal(BREATH, rotation((AXIS_SCALE * self.breath, 0., 0.))))
        return HandSamples(batch.command_id, batch.objectives + goals + (breath,), speed)


class CoreAnatomy(HairAnatomy):
    def __init__(self, body, source):
        super().__init__(body, source)
        marker = Segment(BREATH, BREATH, CHEST, "torso", Transform(ZERO, IDENTITY_Q), .001, True)
        self.segments = MappingProxyType({**self.segments, BREATH: marker})
        self.preview |= CARRIERS
        self.visual |= frozenset(CHARTS)
        self.axes = {k: tuple(rotate(inverse(self.bind[k].orientation_xyzw), axis) for axis in axes)
                     for k, (_, axes) in CHARTS.items()}
        self.bind = self.fk()

    def fk(self, rotations=None):
        rotations = rotations or {}
        previous = super().fk({k: q for k, q in rotations.items() if k not in CARRIERS})
        if not any(rotations.get(k, IDENTITY_Q) != IDENTITY_Q for k in CHARTS):
            if BREATH not in self.segments:
                return previous
            return MappingProxyType({**previous, BREATH: previous[CHEST]})
        poses = {}
        for key, segment in self.segments.items():
            parent = segment.parent
            if key == BREATH:
                poses[key] = poses[CHEST]
                continue
            current = previous[key]
            target = rotations.get(key, IDENTITY_Q)
            if parent is None or (poses[parent] is previous[parent] and target == IDENTITY_Q):
                poses[key] = current
                continue
            old_parent = previous[parent]
            undo = inverse(old_parent.orientation_xyzw)
            q = multiply(undo, current.orientation_xyzw)
            if target != IDENTITY_Q and key in CHARTS:
                angles = np.asarray(rotation_vector(target)) / AXIS_SCALE * CHARTS[key][0]
                for degrees, axis in zip(angles, self.axes[key]):
                    q = multiply(q, rotation(tuple(radians(degrees) * component for component in axis)))
            poses[key] = poses[parent].compose(Transform(
                rotate(undo, sub(current.position_m, old_parent.position_m)), q
            ))
        return MappingProxyType(poses)

    def breath(self, state):
        return float(np.clip(rotation_vector(state.joints[BREATH].orientation_xyzw)[0] / AXIS_SCALE, 0., 1.))


class CoreMotor(HairMotor):
    def __init__(self, body):
        source = read(OUT / "source.json")
        anatomy = CoreAnatomy(body, source)
        OralMotor.__init__(self, anatomy)
        self.hair = HairPhysics(anatomy, source)
        self.settings = Settings()
        self.frame = self.hair.frame(self.state, 0., self.settings)

    def _curve(self, begin, velocity, acceleration, end, speed):
        curve = super()._curve(begin, velocity, acceleration, end, speed)
        if curve is None:
            return None
        for key in CHARTS:
            points = curve.p[:, self.kinematics.indices[key]]
            if np.linalg.norm(points, axis=1).max() > AXIS_SCALE + 1.e-8:
                return None
        breathing = curve.p[:, self.kinematics.indices[BREATH]]
        if (breathing[:, 0].min() < -1.e-8 or breathing[:, 0].max() > AXIS_SCALE + 1.e-8
                or abs(breathing[:, 1:]).max() > 1.e-8):
            return None
        return curve
