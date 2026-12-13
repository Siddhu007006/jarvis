"""Bounded UES stance objectives for the pinned rig's double support pose."""

from dataclasses import dataclass
from math import acos, degrees, radians, sqrt
from types import MappingProxyType

import numpy as np

from BlackPrince.core_body.profile import CoreAnatomy, CoreMotor
from BlackPrince.hair28.dynamics import HairPhysics, OUT, Settings
from BlackPrince.oral27.profile import OralMotor
from BlackPrince.ues.anatomy import IDENTITY_Q, Segment, Transform, add, dot, inverse, multiply, norm, rotate, sub
from BlackPrince.ues.motor import JointGoal, finite_between, shortest_rotation
from BlackPrince.ues.publication import read
from BlackPrince.ues1.kinematics import Target, rotation, rotation_vector


HIPS = "joint.hips"
SHIFT = "body.stance.shift"
HEADING = "body.stance.heading"
SCHEMA = "mk37.ues.stance/1"
SIDES = ("left", "right")
NEUTRAL = (0., 0., 0.)
_CARRIERS = (SHIFT, HEADING)
TRAVEL = "body.contact.travel"
FOOT_OFFSETS = {side: f"body.contact.{side}_offset" for side in SIDES}
_CONTACT = (TRAVEL, *FOOT_OFFSETS.values())
_CHANNELS = (*_CARRIERS, *_CONTACT)
CONTACT_SCALE = .4
_BEND_LIMIT = 31.


@dataclass(frozen=True)
class StanceGoal:
    lateral_m: float = 0.
    forward_m: float = 0.
    lowering_m: float = 0.
    yaw_deg: float = 0.

    def __post_init__(self):
        finite_between(self.lateral_m, -.03, .03)
        finite_between(self.forward_m, -.008, .03)
        finite_between(self.lowering_m, 0., .028)
        finite_between(self.yaw_deg, -12., 12.)
        # The unflexed source legs are at full extension. Every off-axis
        # endpoint supplies a little lowering for leg reach.
        required = .16 * abs(self.lateral_m) + .20 * abs(self.forward_m) + .00030 * abs(self.yaw_deg)
        if self.lowering_m + 1.e-8 < required:
            raise ValueError("A shifted or turned stance needs knee clearance.")

    def to_wire(self):
        return {"schema": SCHEMA, "lateral_m": self.lateral_m, "forward_m": self.forward_m,
                "lowering_m": self.lowering_m, "yaw_deg": self.yaw_deg}

    def objectives(self):
        return (Target(JointGoal(SHIFT, rotation((self.lateral_m, self.forward_m, self.lowering_m)))),
                Target(JointGoal(HEADING, rotation((0., 0., self.yaw_deg / 240.)))))


def _leg(upper, knee, foot, new_upper, target):
    thigh, shin = sub(knee.position_m, upper.position_m), sub(foot.position_m, knee.position_m)
    upper_length, lower_length = norm(thigh), norm(shin)
    axis = sub(target.position_m, new_upper)
    distance = norm(axis)
    if not abs(upper_length - lower_length) < distance <= upper_length + lower_length + 1.e-8:
        raise ValueError("The stance exceeds the reach of an anchored leg.")
    direction = tuple(v / distance for v in axis)
    straight = (distance**2 + upper_length**2 - lower_length**2) / (2. * distance)
    bend = sqrt(max(0., upper_length**2 - straight**2))
    forward = (0., -1., 0.)
    pole = sub(forward, tuple(dot(direction, forward) * v for v in direction))
    new_knee = add(new_upper, tuple(straight * d + bend * p / norm(pole) for d, p in zip(direction, pole)))
    new_thigh, new_shin = sub(new_knee, new_upper), sub(target.position_m, new_knee)
    flex = degrees(acos(max(-1., min(1., dot(new_thigh, new_shin) / (upper_length * lower_length)))))
    if flex > _BEND_LIMIT:
        raise ValueError("The standing preview exceeds its knee flexion range.")
    return (Transform(new_upper, multiply(shortest_rotation(thigh, new_thigh), upper.orientation_xyzw)),
            Transform(new_knee, multiply(shortest_rotation(shin, new_shin), knee.orientation_xyzw)), target)


def contact_channels(rotations):
    return {key: tuple(value / CONTACT_SCALE for value in rotation_vector(rotations.get(key, IDENTITY_Q)))
            for key in _CONTACT}


def _check_contacts(previous, contacts):
    for side in SIDES:
        value = contacts[FOOT_OFFSETS[side]]
        finite_between(value[0], -.135 - 1.e-8, .135 + 1.e-8)
        finite_between(value[1], -.145 - 1.e-8, .145 + 1.e-8)
    finite_between(contacts[TRAVEL][0], -.205, .205)
    finite_between(contacts[TRAVEL][1], -.181, .181)
    left, right = (contacts[FOOT_OFFSETS[side]] for side in SIDES)
    for foot in (left, right):
        finite_between(foot[2], -1.e-8, .022 + 1.e-8)
    if contacts[TRAVEL][2] != 0. or min(left[2], right[2]) > 1.e-8:
        raise ValueError("At least one foot must remain on the reference ground.")
    width = (previous["joint.left_foot"].position_m[0] + left[0]
             - previous["joint.right_foot"].position_m[0] - right[0])
    if width < .090:
        raise ValueError("The proposed foot placements cross the stance envelope.")


class StanceAnatomy:
    def __init__(self, body, source):
        self.core = CoreAnatomy(body, source)
        markers = {name: Segment(name, name, HIPS, "torso", Transform(NEUTRAL, IDENTITY_Q), .001, True)
                   for name in _CHANNELS}
        self.segments = MappingProxyType({**self.core.segments, **markers})
        self.preview = self.core.preview | frozenset(_CHANNELS)
        self.leg_chains = {side: tuple(f"joint.{side}_{part}" for part in ("upper_leg", "lower_leg", "foot"))
                           for side in SIDES}
        for upper, knee, foot in self.leg_chains.values():
            if (self.segments[upper].parent, self.segments[knee].parent, self.segments[foot].parent) != (HIPS, upper, knee):
                raise ValueError("Standing support is calibrated to the pinned leg hierarchy.")
        self.bind = self.fk()

    def __getattr__(self, name):
        return getattr(self.core, name)

    def ancestors(self, joint):
        parent = self.segments[joint].parent
        while parent is not None:
            yield parent
            parent = self.segments[parent].parent

    @staticmethod
    def _decode(rotations):
        x, y, z = rotation_vector(rotations.get(SHIFT, IDENTITY_Q))
        roll, pitch, yaw = rotation_vector(rotations.get(HEADING, IDENTITY_Q))
        if abs(roll) > 1.e-8 or abs(pitch) > 1.e-8:
            raise ValueError("Standing heading accepts only yaw.")
        return StanceGoal(x, y, max(0., z) if z >= -1.e-10 else z, yaw * 240.)

    def fk(self, rotations=None):
        rotations = rotations or {}
        previous = self.core.fk({name: q for name, q in rotations.items() if name not in _CHANNELS})
        goal = self._decode(rotations)
        contacts = contact_channels(rotations)
        if goal == StanceGoal() and all(value == NEUTRAL for value in contacts.values()):
            return MappingProxyType({**previous, **dict.fromkeys(_CHANNELS, previous[HIPS])})
        if any(rotations.get(joint, IDENTITY_Q) != IDENTITY_Q for joint in (HIPS, *(chain[0] for chain in self.leg_chains.values()))):
            raise ValueError("Standing support owns pelvis and hip actuation.")
        moved, legs = self._solve_stance(previous, goal, contacts)
        overrides = {HIPS: moved, **dict.fromkeys(_CHANNELS, moved), **legs}
        poses = {}
        for name, segment in self.segments.items():
            parent = segment.parent
            if name in overrides:
                poses[name] = overrides[name]
            elif parent is None or poses[parent] is previous[parent]:
                poses[name] = previous[name]
            else:
                origin, child = previous[parent], previous[name]
                undo = inverse(origin.orientation_xyzw)
                local = Transform(rotate(undo, sub(child.position_m, origin.position_m)),
                                  multiply(undo, child.orientation_xyzw))
                poses[name] = poses[parent].compose(local)
        return MappingProxyType(poses)

    def _solve_stance(self, previous, goal, contacts):
        _check_contacts(previous, contacts)
        original = previous[HIPS]
        position = add(add(original.position_m, contacts[TRAVEL]), (goal.lateral_m, -goal.forward_m, -goal.lowering_m))
        moved = Transform(position,
                          multiply(rotation((0., 0., radians(goal.yaw_deg))), original.orientation_xyzw))
        legs = {}
        for side, chain in self.leg_chains.items():
            upper, knee, foot = (previous[name] for name in chain)
            offset = contacts[FOOT_OFFSETS[side]]
            target = foot if offset == NEUTRAL else Transform(add(foot.position_m, offset), foot.orientation_xyzw)
            opposite = "right" if side == "left" else "left"
            if contacts[FOOT_OFFSETS[opposite]][2] > 1.e-8:
                # A geometric registration check at the support foot. The
                # pelvis is a proxy, with no claim about actual centre of mass.
                x, y, _ = target.position_m
                toe_y = previous[f"joint.{side}_toes"].position_m[1] + offset[1]
                if abs(position[0] - x) > .008 or not toe_y <= position[1] <= y:
                    raise ValueError("Pelvis projection leaves the single-support preview corridor.")
            new_upper = moved.point(rotate(inverse(original.orientation_xyzw), sub(upper.position_m, original.position_m)))
            legs.update(zip(chain, _leg(upper, knee, foot, new_upper, target), strict=True))
        return moved, legs


class StanceMotor(CoreMotor):
    def __init__(self, body):
        source = read(OUT / "source.json")
        anatomy = StanceAnatomy(body, source)
        OralMotor.__init__(self, anatomy)
        self.hair = HairPhysics(anatomy, source)
        self.settings = Settings()
        self.frame = self.hair.frame(self.state, 0., self.settings)

    def _curve(self, begin, velocity, acceleration, end, speed):
        curve = super()._curve(begin, velocity, acceleration, end, speed)
        if curve is None:
            return None
        kin = self.kinematics
        if not any(np.any(curve.p[:, kin.indices[channel]]) for channel in _CHANNELS):
            return curve
        # Combined geometric envelope check. The existing planner also bounds
        # each interval's velocity and acceleration. Runtime FK rechecks reach.
        try:
            for fraction in np.linspace(0., 1., 13):
                sample = curve.sample(float(fraction) * curve.seconds)[0]
                rotations = {channel: rotation(sample[kin.indices[channel]]) for channel in _CHANNELS}
                kin.anatomy._solve_stance(kin.anatomy.bind, kin.anatomy._decode(rotations), contact_channels(rotations))
        except ValueError:
            return None
        return curve
