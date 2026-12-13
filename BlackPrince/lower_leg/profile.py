"""Staged unloaded knee flexion through the cumulative UES pose publisher."""

from dataclasses import dataclass
from math import radians
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from BlackPrince.core_body.profile import CoreAnatomy, CoreGoal, CoreMotor
from BlackPrince.hair28.dynamics import HairPhysics, OUT, Settings
from BlackPrince.hand23.profile import HandSamples, MAX_JOINT_GOALS
from BlackPrince.oral27.profile import OralMotor
from BlackPrince.ues.anatomy import IDENTITY_Q, Transform, inverse, multiply, rotate, sub
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues.publication import read
from BlackPrince.ues1.kinematics import Target, rotation, rotation_vector


SCHEMA = "mk37.ues2.knee_goal/1"
KNEES = ("joint.left_lower_leg", "joint.right_lower_leg")
MAX_FLEXION = 65.
_CARRIER = .080


def tibial_internal_deg(flexion):
    """Small model-specific unlock curve over the first 30 degrees."""
    fraction = min(1., flexion / 30.)
    return 3. * fraction * fraction * (3. - 2. * fraction)


@dataclass(frozen=True)
class KneeGoal:
    left_deg: float | None = None
    right_deg: float | None = None

    def __post_init__(self):
        if self.left_deg is None and self.right_deg is None:
            raise ValueError("Select at least one knee.")
        for value in (self.left_deg, self.right_deg):
            if value is not None:
                finite_between(value, 0., MAX_FLEXION)

    def to_wire(self):
        return {"schema": SCHEMA, "left_deg": self.left_deg, "right_deg": self.right_deg}

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or set(data) != {"schema", "left_deg", "right_deg"}
                or data["schema"] != SCHEMA):
            raise ValueError("Unsupported knee goal contract.")
        return cls(data["left_deg"], data["right_deg"])

    def compile(self, *, core=None, speed=.33):
        targets = tuple(Target(JointGoal(key, rotation((_CARRIER * degrees / MAX_FLEXION, 0., 0.))))
                        for key, degrees in zip(KNEES, (self.left_deg, self.right_deg), strict=True)
                        if degrees is not None)
        return (core.compile(speed=speed, extras=targets) if core is not None else
                HandSamples(uuid4().hex, targets, speed))


GUIDES = {
    "left": (KneeGoal(left_deg=46.), None),
    "right": (KneeGoal(right_deg=46.), None),
    "both": (KneeGoal(60., 60.), None),
    "combined": (KneeGoal(47., 32.), CoreGoal(left_hip_deg=(16., 3., 0.), right_hip_deg=(8., 0., 0.))),
}


class LowerLegAnatomy(CoreAnatomy):
    def __init__(self, body, source):
        super().__init__(body, source)
        for side, knee in zip(("left", "right"), KNEES, strict=True):
            if (self.segments[knee].parent != f"joint.{side}_upper_leg"
                    or self.segments[f"joint.{side}_foot"].parent != knee):
                raise ValueError("The expected thigh–tibia–foot hierarchy changed.")
        self.preview |= frozenset(KNEES)
        self.visual |= frozenset(KNEES)
        self._axes = {knee: tuple(rotate(inverse(self.bind[knee].orientation_xyzw), axis)
                                  for axis in ((1., 0., 0.), (0., 0., -sign)))
                      for knee, sign in zip(KNEES, (1., -1.), strict=True)}

    @staticmethod
    def flexion(carrier):
        value, side, axial = rotation_vector(carrier)
        if not -1.e-8 <= value <= _CARRIER + 1.e-8 or max(abs(side), abs(axial)) > 1.e-8:
            raise ValueError("Knee flexion must remain in its staged one-axis envelope.")
        return min(MAX_FLEXION, max(0., value * MAX_FLEXION / _CARRIER))

    def fk(self, rotations=None):
        rotations = rotations or {}
        previous = super().fk({name: value for name, value in rotations.items() if name not in KNEES})
        goals = {name: self.flexion(rotations[name]) for name in KNEES
                 if rotations.get(name, IDENTITY_Q) != IDENTITY_Q}
        if not goals:
            return previous
        poses = {}
        for name, segment in self.segments.items():
            parent = segment.parent
            source = previous[name]
            if parent is None or (poses[parent] is previous[parent] and name not in goals):
                poses[name] = source
                continue
            source_parent = previous[parent]
            relative = inverse(source_parent.orientation_xyzw)
            local = multiply(relative, source.orientation_xyzw)
            if name in goals:
                flexion = goals[name]
                hinge, roll = self._axes[name]
                local = multiply(local, rotation(tuple(radians(flexion) * component for component in hinge)))
                local = multiply(local, rotation(tuple(radians(tibial_internal_deg(flexion)) * component
                                                        for component in roll)))
            parent_pose = poses[parent]
            position = (source.position_m if parent_pose is source_parent else
                        parent_pose.point(rotate(relative, sub(source.position_m, source_parent.position_m))))
            poses[name] = Transform(position, multiply(parent_pose.orientation_xyzw, local))
        return MappingProxyType(poses)

    def knees(self, state):
        return {name: self.flexion(state.joints[name].orientation_xyzw) for name in KNEES}


class LowerLegMotor(CoreMotor):
    def __init__(self, body):
        source = read(OUT / "source.json")
        anatomy = LowerLegAnatomy(body, source)
        OralMotor.__init__(self, anatomy)
        self.hair = HairPhysics(anatomy, source)
        self.settings = Settings()
        self.frame = self.hair.frame(self.state, 0., self.settings)

    def _curve(self, begin, velocity, acceleration, end, speed):
        curve = super()._curve(begin, velocity, acceleration, end, speed)
        if curve is None:
            return None
        # Keep all animated and held carriers inside the sole publisher's batch bound.
        if sum(bool(np.any(curve.p[:, index])) for index in self.kinematics.indices.values()) > MAX_JOINT_GOALS:
            return None
        for knee in KNEES:
            values = curve.p[:, self.kinematics.indices[knee]]
            if (values[:, 0].min() < -1.e-8 or values[:, 0].max() > _CARRIER + 1.e-8
                    or np.abs(values[:, 1:]).max() > 1.e-8):
                return None
        return curve
