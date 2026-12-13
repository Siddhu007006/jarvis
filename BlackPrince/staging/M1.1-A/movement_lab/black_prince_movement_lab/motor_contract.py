"""Portable command and feedback types. No Blender imports."""
from dataclasses import dataclass, field
from math import isfinite, sqrt

SIDES = ("L", "R")
DIGITS = ("thumb", "index", "middle", "ring", "little")


def point(value):
    v = tuple(float(x) for x in value)
    if len(v) != 3 or not all(isfinite(x) for x in v):
        raise ValueError("Expected three finite coordinates in metres")
    return v


@dataclass(frozen=True)
class GripTarget:
    shape: str
    center: tuple
    radius: float
    axis: tuple = (0., 0., 1.)
    half_length: float = .10

    def __post_init__(self):
        if self.shape not in {"sphere", "cylinder"}:
            raise ValueError("Unsupported grip primitive")
        if not isfinite(self.radius) or not .012 <= self.radius <= .065:
            raise ValueError("Grip radius must be 12 to 65 mm")
        if not isfinite(self.half_length) or not .035 <= self.half_length <= .25:
            raise ValueError("Half length must be 35 to 250 mm")
        axis = point(self.axis)
        length = sqrt(sum(v*v for v in axis))
        if length <= 1e-6:
            raise ValueError("Grip axis must be nonzero")
        object.__setattr__(self, "axis", tuple(v/length for v in axis))
        object.__setattr__(self, "center", point(self.center))


@dataclass(frozen=True)
class Command:
    joints: dict = field(default_factory=dict)
    wrist_targets: dict = field(default_factory=dict)
    grips: dict = field(default_factory=dict)
    pinches: dict = field(default_factory=dict)
    bilateral_contact: str = "none"

    def __post_init__(self):
        for column in (self.joints, self.wrist_targets, self.grips, self.pinches):
            if set(column).difference(SIDES):
                raise ValueError("Side must be L or R")
        if self.bilateral_contact not in {"none", "palms", "index"}:
            raise ValueError("Unknown bilateral contact intent")
        if any(v not in DIGITS[1:] for v in self.pinches.values()):
            raise ValueError("A thumb can target one of the four non-thumb digits")
        if set(self.grips) & set(self.pinches):
            raise ValueError("A hand cannot grip an object and pinch a finger in one command")
        if any(not isinstance(obj, GripTarget) for obj in self.grips.values()):
            raise ValueError("Grip request requires a GripTarget")
        object.__setattr__(self, "wrist_targets", {s: point(v) for s, v in self.wrist_targets.items()})


@dataclass(frozen=True)
class Feedback:
    status: str
    joint_values: dict
    wrist_m: dict
    target_errors_mm: dict
    collisions_mm: dict
    contacts: dict
    accepted_fraction: float
    corrective_mm: dict
    notes: tuple = ()
