"""Reproduce an anatomical hinge and distributed roll in the shared UES motor."""
from dataclasses import asdict, dataclass
from math import atan2, degrees
from types import MappingProxyType
from uuid import uuid4

from BlackPrince.shoulder21.profile import SIDES, ShoulderAnatomy, ShoulderGoal, about, key
from BlackPrince.ues.anatomy import IDENTITY_Q, Transform, cross, dot, inverse, multiply, norm, rotate, sub
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues1.kinematics import AXIS_BOUND_RAD, Target, rotation, rotation_vector
from BlackPrince.ues1.motion import ContinuousMotor, Move

SCHEMA = "mk37.ues2.arm_move/1"
MAX_FLEX = 138.
ROLL_SCALE = 165.
EPS = 1e-7
FORWARD = (0., -1., 0.)
UP = (0., 0., 1.)
SETTINGS = ("flexion_deg", "pronation_deg")


def unit(vector):
    length = norm(vector)
    if length < 1e-8:
        raise ValueError("Degenerate anatomical reference")
    return tuple(v / length for v in vector)


def in_plane(vector, axis):
    return unit(sub(vector, tuple(dot(axis, vector) * v for v in axis)))


def signed_angle(a, b, axis):
    return degrees(atan2(dot(axis, cross(a, b)), dot(a, b)))


@dataclass(frozen=True)
class ElbowGoal:
    flexion_deg: float
    pronation_deg: float

    def __post_init__(self):
        # Preserve closed chart endpoints despite quaternion roundoff.
        f = self.flexion_deg
        if type(f) in (float, int):
            if -EPS <= f < 0.:
                object.__setattr__(self, "flexion_deg", 0.)
            elif MAX_FLEX < f <= MAX_FLEX + EPS:
                object.__setattr__(self, "flexion_deg", MAX_FLEX)
        finite_between(self.flexion_deg, 0., MAX_FLEX)
        finite_between(self.pronation_deg, -72., 96.)


class ArmFrame:
    def __init__(self, side, model, bind):
        self.lower = key(side, "lower_arm")
        self.upper = key(side, "upper_arm")
        self.hand = key(side, "hand")
        self.twist = f"helper.arm_lower_s_{side[0]}"
        if (model.segments[self.lower].parent != self.upper or
                any(model.segments[k].parent != self.lower for k in (self.hand, self.twist))):
            raise ValueError("The pinned forearm hierarchy has changed")
        self.origin = bind[self.lower].position_m
        shaft = sub(bind[self.hand].position_m, self.origin)
        self.length = norm(shaft)
        self.axis = unit(shaft)
        self.hinge = unit(cross(self.axis, FORWARD))
        radial = sub(bind[key(side, "index_proximal")].position_m,
                     bind[key(side, "little_proximal")].position_m)
        self.radial = in_plane(radial, self.axis)
        self.sign = 1. if side == "left" else -1.
        up = in_plane(UP, self.axis)
        self.bind_pronation = -self.sign * signed_angle(self.radial, up, self.axis)
        if not 75. < self.bind_pronation < 95.:
            raise ValueError("The pinned thumb-up calibration has changed")
        self.bind_goal = ElbowGoal(0., self.bind_pronation)
        self.hinge_local = rotate(inverse(bind[self.lower].orientation_xyzw), self.hinge)
        self.roll_local = {
            k: rotate(inverse(bind[k].orientation_xyzw), self.axis) for k in (self.hand, self.twist)
        }
        self.mid_fraction = dot(sub(bind[self.twist].position_m, self.origin), self.axis) / self.length
        self.bind = bind

    def limits(self, flexion):
        # Linear/convex bounds preserve the envelope between rested endpoints.
        reserve = max(.55 * (20. - flexion), .30 * (flexion - 106.), 0.)
        return -70. + reserve, self.bind_pronation + (72. - self.bind_pronation) * flexion / MAX_FLEX

    def encode(self, goal):
        lo, hi = self.limits(goal.flexion_deg)
        if not lo - EPS <= goal.pronation_deg <= hi + EPS:
            raise ValueError(f"At {goal.flexion_deg:.1f}° flexion, forearm roll is {lo:.1f}° to {hi:.1f}°")
        return rotation((AXIS_BOUND_RAD * goal.flexion_deg / MAX_FLEX,
                         AXIS_BOUND_RAD * (goal.pronation_deg - self.bind_pronation) / ROLL_SCALE, 0.))

    def decode(self, carrier):
        x, y, z = rotation_vector(carrier)
        if abs(z) > EPS:
            raise ValueError("The elbow chart has only flexion and forearm roll")
        return ElbowGoal(x / AXIS_BOUND_RAD * MAX_FLEX,
                         self.bind_pronation + y / AXIS_BOUND_RAD * ROLL_SCALE)

    def roll(self, goal):
        return self.sign * (goal.pronation_deg - self.bind_pronation)

    def deltas(self, goal):
        roll = self.roll(goal)
        return {
            self.lower: about(self.hinge_local, goal.flexion_deg),
            self.twist: about(self.roll_local[self.twist], self.mid_fraction * roll),
            self.hand: about(self.roll_local[self.hand], roll),
        }

    def measure(self, poses):
        parent, elbow, hand = (poses[k].orientation_xyzw for k in (self.upper, self.lower, self.hand))
        before = multiply(parent, inverse(self.bind[self.upper].orientation_xyzw))
        bend = multiply(elbow, inverse(self.bind[self.lower].orientation_xyzw))
        end = multiply(hand, inverse(self.bind[self.hand].orientation_xyzw))
        flexion = signed_angle(rotate(before, self.axis), rotate(bend, self.axis),
                               rotate(before, self.hinge))
        twist = signed_angle(rotate(bend, self.radial), rotate(end, self.radial),
                             rotate(bend, self.axis))
        return flexion, self.bind_pronation + self.sign * twist


@dataclass(frozen=True)
class ArmMove:
    left: ElbowGoal | None = None
    right: ElbowGoal | None = None
    left_shoulder: ShoulderGoal | None = None
    right_shoulder: ShoulderGoal | None = None
    speed: float = .30
    schema: str = SCHEMA

    def to_wire(self):
        return {"schema": self.schema, "angle_unit": "deg", "speed": self.speed,
                **{n: asdict(getattr(self, n)) if getattr(self, n) is not None else None
                   for n in ("left", "right", "left_shoulder", "right_shoulder")}}

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or set(data) !=
                {"left", "right", "left_shoulder", "right_shoulder", "speed", "schema", "angle_unit"}
                or data["schema"] != SCHEMA or data["angle_unit"] != "deg"):
            raise ValueError("Expected a versioned arm command in degrees")
        goals = {}
        for name, kind in (("left", ElbowGoal), ("right", ElbowGoal),
                           ("left_shoulder", ShoulderGoal), ("right_shoulder", ShoulderGoal)):
            value = data[name]
            if value is not None:
                if type(value) is not dict or set(value) != set(kind.__dataclass_fields__):
                    raise ValueError(f"Invalid {name} objective")
                goals[name] = kind(**value)
        return cls(**goals, speed=data["speed"])

    def compile(self, motor):
        profile = motor.kinematics.anatomy
        if not isinstance(profile, ArmAnatomy) or self.schema != SCHEMA or motor.active:
            raise ValueError("Use the arm profile and wait for the motor to settle")
        targets = []
        for side in SIDES:
            arm = getattr(self, side)
            if arm is not None:
                if not isinstance(arm, ElbowGoal):
                    raise ValueError("Expected a bounded elbow objective")
                frame = profile.arms[side]
                targets.append(Target(JointGoal(frame.lower, frame.encode(arm))))
            shoulder = getattr(self, f"{side}_shoulder")
            if shoulder is not None:
                if not isinstance(shoulder, ShoulderGoal):
                    raise ValueError("Expected a bounded shoulder objective")
                humerus, clavicle = shoulder.encode()
                targets.extend((Target(JointGoal(key(side, "upper_arm"), humerus)),
                                Target(JointGoal(key(side, "shoulder"), clavicle))))
        if not targets:
            raise ValueError("Select at least one anatomical objective")
        return Move(uuid4().hex, tuple(targets), finite_between(self.speed, .15, .40))


class ArmAnatomy(ShoulderAnatomy):
    """An independent FK profile over the unchanged UES controller and publisher."""

    def __init__(self, body):
        super().__init__(body)
        # Keep the exact published UES-2.1 mapping as the composition boundary.
        self.shoulders = ShoulderAnatomy(body)
        self.arms = {side: ArmFrame(side, body, self.bind) for side in SIDES}
        self.preview |= frozenset(frame.lower for frame in self.arms.values())
        self.visual = self.preview | frozenset(
            k for frame in self.arms.values() for k in (frame.hand, frame.twist))

    def goals(self, snapshot):
        return {side: frame.decode(snapshot.joints[frame.lower].orientation_xyzw)
                for side, frame in self.arms.items()}

    def fk(self, rotations=None):
        rotations = rotations or {}
        if not rotations.keys() <= self.preview:
            raise ValueError("Unsupported actuator in arm chart")
        poses = self.shoulders.fk({k: q for k, q in rotations.items() if k in self.shoulders.preview})
        deltas = {}
        for frame in self.arms.values():
            q = rotations.get(frame.lower, IDENTITY_Q)
            if q != IDENTITY_Q:
                goal = frame.decode(q)
                frame.encode(goal)  # All interpolation samples must obey the same envelope.
                deltas.update(frame.deltas(goal))
        if not deltas:
            return poses
        result = {}
        for k, segment in self.segments.items():
            q = deltas.get(k, IDENTITY_Q)
            parent = segment.parent
            if q == IDENTITY_Q and (parent is None or result[parent] is poses[parent]):
                result[k] = poses[k]
                continue
            rest = segment.rest
            local = Transform(rest.position_m, multiply(rest.orientation_xyzw, q))
            result[k] = result[parent].compose(local)
        return MappingProxyType(result)

    def feedback(self, state):
        rows = {}
        for side, goal in self.goals(state).items():
            frame = self.arms[side]
            flexion, pronation = frame.measure(state.pose.transforms)
            rows[side] = {"objective_deg": asdict(goal),
                          "measured_flexion_deg": flexion, "measured_pronation_deg": pronation,
                          "pronation_limits_deg": frame.limits(goal.flexion_deg),
                          "wrist_rig_m": state.pose.transforms[frame.hand].position_m}
        return {"schema": "mk37.ues2.arm_feedback/1", "pose_revision": state.revision,
                "sides": rows, "shoulders": self.shoulders.feedback(state)["sides"]}


def engine(model):
    return ContinuousMotor(ArmAnatomy(model))
