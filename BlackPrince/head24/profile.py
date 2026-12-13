"""Canonical cervical chart and spatial aiming through the existing UES motor."""
from dataclasses import asdict, dataclass
from math import acos, atan2, cos, degrees, hypot, radians, sin
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from BlackPrince.hand23.profile import HandMotor, HandSamples, MAX_JOINT_GOALS
from BlackPrince.hand23r1.arch import Anatomy as HandAnatomy
from BlackPrince.ues.anatomy import IDENTITY_Q, Transform, inverse, multiply, rotate, sub, vector
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues1.kinematics import AXIS_BOUND_RAD, Target, rotation, rotation_vector

NECK, HEAD, CHEST = "joint.neck", "joint.head", "joint.chest"
SCHEMA = "mk37.ues2.cervical_goal/1"
# Asset-specific diagnostic limits, degrees. Positive pitch looks up.
LIMITS = {NECK: (24., 18., 17.), HEAD: (23., 35., 13.), CHEST: (8., 10., 6.)}
FORWARD = (0., -1., 0.)


def load_chart(key, angles):
    v = np.asarray(vector(angles, 3)) / LIMITS[key]
    # A convex envelope reduces remaining lateral and axial range at end-range.
    if not in_envelope(v):
        raise ValueError(f"{key}: combined cervical limits exceeded")
    return v


def in_envelope(n):
    p, y, t = np.abs(n)
    return float(p*p + y*y + t*t + .52*p*(y+t) + .42*y*t) <= 1. + 1e-8


def encode(key, angles):
    # Reserve headroom in v1's quaternion carriers for smooth velocity changes.
    return rotation(load_chart(key, angles) * (.75 * AXIS_BOUND_RAD))


def decode(key, carrier):
    return tuple(map(float, np.asarray(rotation_vector(carrier)) * LIMITS[key] / (.75 * AXIS_BOUND_RAD)))


@dataclass(frozen=True)
class CervicalMove:
    neck_deg: tuple | None = None
    head_deg: tuple | None = None
    chest_deg: tuple | None = None
    speed: float = .45

    def __post_init__(self):
        finite_between(self.speed, .15, .50)
        for key,value in zip(LIMITS,(self.neck_deg,self.head_deg,self.chest_deg)):
            if value is not None:
                load_chart(key,value)

    def to_wire(self):
        return {"schema":SCHEMA,"angle_unit":"deg",**asdict(self)}

    @classmethod
    def from_wire(cls, record):
        fields = {"neck_deg","head_deg","chest_deg","speed"}
        if (type(record) is not dict or set(record)!=fields|{"schema","angle_unit"}
                or record["schema"]!=SCHEMA or record["angle_unit"]!="deg"):
            raise ValueError("Expected a versioned cervical objective in degrees")
        return cls(**{key:tuple(record[key]) if isinstance(record[key],list) else record[key]
                      for key in fields})

    def compile(self, extras=()):
        targets = tuple(Target(JointGoal(key, encode(key, value)))
                        for key, value in zip(LIMITS, (self.neck_deg, self.head_deg, self.chest_deg))
                        if value is not None)
        return HandSamples(uuid4().hex, targets + tuple(extras), self.speed)


class CervicalAnatomy(HandAnatomy):
    def __init__(self, body):
        super().__init__(body)
        self.preview |= frozenset(LIMITS)
        self.visual |= frozenset(LIMITS)
        self.chart_axes = {k: tuple(rotate(inverse(self.bind[k].orientation_xyzw), a)
                                   for a in ((-1., 0., 0.), (0., 0., 1.), (0., -1., 0.)))
                           for k in LIMITS}
        self.forward_local = rotate(inverse(self.bind[HEAD].orientation_xyzw), FORWARD)
        self.look_local = rotate(inverse(self.bind[HEAD].orientation_xyzw), (0., -.025, .052))

    def local_delta(self, key, angles):
        axial, pitch, tilt = (rotation(np.asarray(self.chart_axes[key][i]) * radians(angles[i]))
                              for i in (1, 0, 2))
        return multiply(multiply(axial, pitch), tilt)

    def deltas(self, rotations):
        vals = {}
        for k in LIMITS:
            vals[k] = r = decode(k, rotations.get(k, IDENTITY_Q))
            load_chart(k, r)
        p, y, t = vals[NECK]
        hp, hy, ht = vals[HEAD]
        # Coupling shares lower-cervical intent with the skull joint and changes
        # with flexion and direction. These coefficients are staging assumptions.
        sharing = 1. - .33 * abs(p) / LIMITS[NECK][0]
        vals[NECK] = (.86*p, .88*y + .12*t, t + .14*sharing*y)
        vals[HEAD] = (hp + .14*p, hy + .12*y, ht - .14*sharing*y)
        return {k:self.local_delta(k, a) for k,a in vals.items()}

    def fk(self, rotations=None):
        rotations = rotations or {}
        previous = super().fk({k:q for k,q in rotations.items() if k not in LIMITS})
        if not any(rotations.get(k, IDENTITY_Q) != IDENTITY_Q for k in LIMITS):
            return previous
        deltas = self.deltas(rotations)
        poses = {}
        for k, segment in self.segments.items():
            parent = segment.parent
            delta = deltas.get(k, IDENTITY_Q)
            current = previous[k]
            if parent is None or (poses[parent] is previous[parent] and delta == IDENTITY_Q):
                poses[k] = current
                continue
            p = previous[parent]
            undo = inverse(p.orientation_xyzw)
            poses[k] = poses[parent].compose(Transform(
                rotate(undo, sub(current.position_m, p.position_m)),
                multiply(multiply(undo, current.orientation_xyzw), delta)))
        return MappingProxyType(poses)

    def target_point(self, yaw_deg, pitch_deg, distance_m=.75):
        y, p = radians(yaw_deg), radians(pitch_deg)
        origin = np.asarray(self.bind[HEAD].point(self.look_local))
        return tuple(map(float, origin + distance_m * np.array((sin(y)*cos(p), -cos(y)*cos(p), sin(p)))))

    def ray(self, pose):
        head = pose[HEAD]
        return np.asarray(head.point(self.look_local)), np.asarray(rotate(head.orientation_xyzw, self.forward_local))

    def aim(self, point, state):
        """Solve to a finite rig-space point with the thorax and other objectives intact."""
        point = np.asarray(vector(point, 3))
        chest = state.pose.transforms[CHEST]
        front = rotate(chest.orientation_xyzw,
                       rotate(inverse(self.bind[CHEST].orientation_xyzw), FORWARD))
        up = rotate(chest.orientation_xyzw,
                    rotate(inverse(self.bind[CHEST].orientation_xyzw), (0.,0.,1.)))
        right = np.cross(front, up) * -1.
        origin, _ = self.ray(state.pose.transforms)
        offset = point - origin
        distance = np.linalg.norm(offset)
        if not .10 <= distance <= 10. or float(offset @ front) <= .025:
            raise ValueError("Target outside the supported forward cervical work area")
        base = {CHEST:state.joints[CHEST].orientation_xyzw}
        # Solve two parameters and distribute them over both joints. A fixed pair
        # avoids an underdetermined solution and gratuitous cervical tilt.
        def angles(x):
            y, p = map(float, x)
            return (.55*p,.37*y,0.),(.45*p,.63*y,0.)

        def residual(x):
            n, h = angles(x)
            pos, ray = self.ray(self.fk({**base, NECK:encode(NECK,n), HEAD:encode(HEAD,h)}))
            delta = point - pos
            return ray - delta / np.linalg.norm(delta)

        angles0 = np.array((degrees(atan2(offset @ right, offset @ front)),
                            degrees(atan2(offset @ up, hypot(offset @ front, offset @ right)))))
        x = angles0.copy()
        for _ in range(10):
            try:
                r = residual(x)
            except ValueError:
                x *= .76
                continue
            if np.linalg.norm(r) <= .006:
                n,h = angles(x)
                return n, h, degrees(2.*np.arcsin(np.linalg.norm(r)/2.))
            try:
                jac = np.stack([(residual(x + a) - r)/.1 for a in ((.1,0.),(0.,.1))], axis=1)
            except ValueError:
                x *= .97
                continue
            step = np.clip(np.linalg.lstsq(jac, -r, rcond=None)[0], -10., 10.)
            for fraction in (1., .5, .25, .125):
                candidate = x + step*fraction
                try:
                    if np.linalg.norm(residual(candidate)) < np.linalg.norm(r):
                        x = candidate
                        break
                except ValueError:
                    continue
            else:
                break
        raise ValueError("Target requires motion beyond the supported combined limits")

    def error_deg(self, pose, point):
        pos, ray = self.ray(pose)
        delta = np.asarray(point) - pos
        return degrees(acos(float(np.clip(ray @ delta / np.linalg.norm(delta), -1., 1.))))


class CervicalMotor(HandMotor):
    """Keep one publisher and check the chart over the continuous control polygon."""
    def _plan(self, owner, move, *, commit):
        with self._lock:
            self._check_owner(owner)
            if not isinstance(move, HandSamples):
                raise ValueError("Expected compiled anatomical objectives")
            used = {k for k, q in self.kinematics.rotations(self._pose).items() if q != IDENTITY_Q}
            if self._active:
                used |= {t.goal.joint for t in self._active.targets}
            used |= {t.goal.joint for t in move.objectives if t.goal.orientation_xyzw != IDENTITY_Q}
            if len(used)>MAX_JOINT_GOALS:
                raise ValueError("Return some active joints to neutral before extending the objective batch")
            if (self._active and move is not self._active.request
                    and any(t.goal.joint not in LIMITS for t in self._active.targets)):
                raise ValueError("Wait for the combined movement to settle before retargeting")
            return super()._plan(owner,move,commit=commit)

    def _curve(self, begin, velocity, acceleration, end, speed):
        curve = super()._curve(begin, velocity, acceleration, end, speed)
        if curve is None:
            return None
        for k in LIMITS:
            chart = curve.p[:, self.kinematics.indices[k]] / (.75 * AXIS_BOUND_RAD)
            if not all(in_envelope(x) for x in chart):
                return None
        return curve

    def pause(self, owner):
        # Stop at the certified endpoint rather than generating an unchecked brake.
        with self._lock:
            self._check_owner(owner)
            if self._active and not self._active.paused and not self._active.stopping:
                self._active.stopping = "pausing"
                return self._emit(self._active.request.command_id,"pausing",self.feedback.progress)
            return self.feedback


def engine(body):
    return CervicalMotor(CervicalAnatomy(body))
