"""Trajectory, collision gate and continuous execution using the UES pose authority."""
from dataclasses import asdict, dataclass
from math import comb
from threading import RLock
from time import monotonic_ns

import numpy as np

from BlackPrince.ues.anatomy import IDENTITY_Q
from BlackPrince.ues.motor import Command, JointGoal, Motor, Status, finite_between, name
from .kinematics import AXIS_BOUND_RAD, Contact, Kinematics, Plane, Separation, Target

CLEARANCE_TOL_M = .0005
MAX_DT_S = .05
BASE_SPEED_RAD_S = .65
BASE_ACCEL_RAD_S2 = 3.0


@dataclass(frozen=True)
class Move:
    command_id: str
    objectives: tuple
    speed: float = 1.
    constraints: tuple = ()
    preferred: tuple[JointGoal, ...] = ()
    schema: str = "mk37.ues.move/1"

    def __post_init__(self):
        name(self.command_id)
        if self.schema != "mk37.ues.move/1" or type(self.objectives) is not tuple or not 1 <= len(self.objectives) <= 8:
            raise ValueError("Invalid motion schema or objective count")
        if any(not isinstance(t, (Target, Contact)) for t in self.objectives):
            raise ValueError("Expected Target or Contact objectives")
        if (type(self.constraints) is not tuple or len(self.constraints) > 8
                or any(not isinstance(c, (Plane, Separation)) for c in self.constraints)):
            raise ValueError("Invalid or excessive constraints")
        if (type(self.preferred) is not tuple or len(self.preferred) > 14
                or any(not isinstance(g, JointGoal) for g in self.preferred)):
            raise ValueError("Preferred posture must contain joint goals")
        object.__setattr__(self, "speed", finite_between(self.speed, .15, 1.5))


@dataclass(frozen=True)
class Feedback:
    command_id: str | None
    status: str
    pose_revision: int
    timestamp_ns: int
    progress: float
    residuals: tuple = ()
    clearance_m: tuple = ()
    reason: str = ""

    def to_wire(self):
        return {
            "schema": "mk37.ues.motion_feedback/1", "command_id": self.command_id,
            "status": self.status, "pose_revision": self.pose_revision,
            "timestamp_ns": self.timestamp_ns, "progress": self.progress,
            "residuals": [asdict(r) for r in self.residuals],
            "clearance": [{"label": label, "distance_m": distance} for label, distance in self.clearance_m],
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Curve:
    p: np.ndarray
    v: np.ndarray
    a: np.ndarray
    seconds: float

    @classmethod
    def between(cls, begin, velocity, acceleration, end, duration):
        p1 = begin + velocity * duration / 5.
        p2 = acceleration * duration ** 2 / 20. + 2. * p1 - begin
        p = np.stack((begin, p1, p2, end, end, end))
        v = np.diff(p, axis=0) * 5. / duration
        a = np.diff(v, axis=0) * 4. / duration
        return cls(p, v, a, duration)

    @staticmethod
    def _sample(control, u):
        degree = len(control) - 1
        return sum(control[i] * (comb(degree, i) * u ** i * (1. - u) ** (degree - i))
                   for i in range(degree + 1))

    def sample(self, seconds):
        u = min(1., max(0., seconds / self.seconds))
        return tuple(self._sample(control, u) for control in (self.p, self.v, self.a))

    def in_limits(self, speed, accel):
        # The Bernstein convex hull bounds the entire curve, including between ticks.
        return (bool(np.max(np.abs(self.p)) <= AXIS_BOUND_RAD + 1e-10)
                and bool(np.max(np.linalg.norm(self.v, axis=2)) <= speed + 1e-10)
                and bool(np.max(np.linalg.norm(self.a, axis=2)) <= accel + 1e-10))


@dataclass
class Active:
    request: Move
    targets: tuple
    constraints: tuple
    target_order: tuple
    constraint_order: tuple
    curve: Curve
    elapsed: float = 0.
    stopping: str | None = None
    paused: bool = False


def certify_path(curve, kin, constraints, order):
    """Require nonpenetration of selected probes over the complete time interval.

    Interval bounds are conservatively derived from global rotation speed and
    chain lengths. An ambiguous interval fails closed at the subdivision limit.
    """
    if not constraints:
        return True, ""
    max_speed = np.max(np.abs(curve.v), axis=0)
    bounds = [sum(kin.probe_motion_bound(p, max_speed) for p in c.probes) for c in constraints]

    def clearance(t):
        poses = kin.transform_subset(curve.sample(t)[0], order)
        return [c.clearance(poses) for c in constraints]

    for t in (0., curve.seconds):
        for c, distance in zip(constraints, clearance(t)):
            if distance < -CLEARANCE_TOL_M:
                return False, f"blocked by {c.label} at path endpoint ({distance:.6f} m)"
    pending = [(0., curve.seconds, 0)]
    examined = 0
    while pending:
        start, end, depth = pending.pop()
        middle = (start + end) / 2.
        distances = clearance(middle)
        examined += 1
        for c, distance, bound in zip(constraints, distances, bounds):
            if distance < -CLEARANCE_TOL_M:
                return False, f"blocked by {c.label} inside path ({distance:.6f} m)"
            if distance - bound * (end - start) / 2. < -CLEARANCE_TOL_M:
                if depth >= 9 or examined >= 512:
                    return False, f"uncertified clearance for {c.label}"
                pending.extend(((middle, end, depth + 1), (start, middle, depth + 1)))
                break
    return True, ""


class JointSamples:
    """Return planned local samples. Motor still validates writes and evaluates FK."""
    def solve(self, command, current):
        rotations = {key: joint.orientation_xyzw for key,joint in current.joints.items()
                     if joint.orientation_xyzw != IDENTITY_Q}
        rotations.update((goal.joint,goal.orientation_xyzw) for goal in command.objectives)
        return Status.REACHED, rotations, ()


class ContinuousMotor:
    """Caller-clocked execution. The private UES-0 Motor remains the sole pose writer."""

    def __init__(self, anatomy, *, clock=monotonic_ns):
        self.kinematics = Kinematics(anatomy)
        self._publisher = Motor(anatomy, backend=JointSamples(), clock=clock)
        self._clock = clock
        self._lock = RLock()
        self._pose = self.kinematics.bind()
        self._velocity = self.kinematics.bind()
        self._acceleration = self.kinematics.bind()
        self._active = None
        self._owner = None
        self._feedback = Feedback(None, "idle", 0, clock(), 0.)

    @property
    def state(self):
        return self._publisher.state

    @property
    def feedback(self):
        with self._lock:
            return self._feedback

    @property
    def active(self):
        with self._lock:
            return self._active is not None

    def _check_owner(self, owner):
        name(owner)
        if self._owner is not None and owner != self._owner:
            raise PermissionError("Another caller owns this movement pipeline")

    def _emit(self, ident, status, progress, residuals=(), clearances=(), reason=""):
        self._feedback = Feedback(ident, status, self.state.revision, self._clock(),
                                  progress, residuals, clearances, reason)
        return self._feedback

    @staticmethod
    def _curve(begin, velocity, acceleration, end, speed):
        delta = np.max(np.linalg.norm(end - begin, axis=1))
        vmax, amax = BASE_SPEED_RAD_S * speed, BASE_ACCEL_RAD_S2 * speed
        duration = max(.06, delta / vmax)
        while duration <= 8.:
            curve = Curve.between(begin, velocity, acceleration, end, duration)
            if curve.in_limits(vmax, amax):
                return curve
            duration *= 1.19
        return None

    def submit(self, owner, move):
        """Replace an owned plan atomically. A failed update leaves its prior curve intact."""
        return self._plan(owner, move, commit=True)

    def assess(self, owner, move):
        """Run the same feasibility checks without reserving or publishing a command."""
        return self._plan(owner, move, commit=False)

    def _plan(self, owner, move, *, commit):
        with self._lock:
            self._check_owner(owner)
            if not isinstance(move, Move):
                raise ValueError("Expected a versioned Move")
            if self._active and self._active.stopping:
                raise ValueError("Wait for the requested stop before retargeting")

            def feedback(status, residuals, reason=""):
                if commit:
                    return self._emit(move.command_id, status, 0., residuals, reason=reason)
                return Feedback(move.command_id, status, self.state.revision, self._clock(),
                                0., residuals, reason=reason)

            kin = self.kinematics
            targets = tuple(t.target if isinstance(t, Contact) else t for t in move.objectives)
            constraints = move.constraints + tuple(t.plane for t in move.objectives if isinstance(t, Contact))
            if len(constraints) > 8 or len({c.label for c in constraints}) != len(constraints):
                raise ValueError("Constraint names must be distinct and count bounded")
            keys = {p.segment for c in constraints for p in c.probes}
            if not keys <= kin.paths.keys():
                raise ValueError("Unknown constraint probe segment")
            posture = self._pose.copy()
            if move.preferred:
                from .kinematics import rotation_vector
                if len({g.joint for g in move.preferred}) != len(move.preferred):
                    raise ValueError("Duplicate preferred joint")
                for goal in move.preferred:
                    if goal.joint not in kin.indices:
                        raise ValueError("Preferred joint has no actuator")
                    q = rotation_vector(goal.orientation_xyzw)
                    if max(map(abs, q)) > AXIS_BOUND_RAD:
                        raise ValueError("Preferred joint exceeds diagnostic limit")
                    posture[kin.indices[goal.joint]] = q
            _, target_order = kin.configure(targets)
            constraint_order = kin.ordered_ancestors(keys)
            end, residuals, reason = kin.solve(targets, self._pose, posture)
            if end is None:
                kind = "limited" if reason == "joint diagnostic limit" else Status.UNREACHABLE.value
                return feedback(kind, residuals, reason)
            curve = self._curve(self._pose, self._velocity, self._acceleration, end, move.speed)
            if curve is None:
                return feedback("limited", residuals,
                                "No trajectory certified from current velocity and acceleration")
            certified, reason = certify_path(curve, kin, constraints, constraint_order)
            if not certified:
                return feedback("unreachable", residuals, reason)
            paused = self._active is not None and self._active.paused
            status = "paused" if paused else "accepted"
            if not commit:
                return feedback(status, residuals)
            self._active = Active(move, targets, constraints, target_order, constraint_order, curve, paused=paused)
            self._owner = owner
            return feedback(status, kin.residuals(targets, self._pose, target_order))

    def tick(self, elapsed_s):
        """Advance by caller time. Long event-loop stalls never become catch-up jumps."""
        elapsed_s = finite_between(elapsed_s, 0., 60.)
        with self._lock:
            active = self._active
            if active is None or active.paused or elapsed_s == 0.:
                return self._feedback
            advance = min(active.elapsed + min(elapsed_s, MAX_DT_S), active.curve.seconds)
            pose, velocity, acceleration = active.curve.sample(advance)
            goals = tuple(JointGoal(key, value) for key, value in self.kinematics.rotations(pose).items()
                          if value != IDENTITY_Q or self.state.joints[key].orientation_xyzw != IDENTITY_Q)
            ident = active.request.command_id
            if goals:
                update = Command(ident, goals)
                self._publisher.submit(self._owner, update)
                self._publisher.begin(self._owner, ident)
                result = self._publisher.finish(self._owner, ident)
                if result.status != Status.REACHED:
                    self._active = self._owner = None
                    self._velocity = self.kinematics.bind()
                    self._acceleration = self.kinematics.bind()
                    return self._emit(ident, "failed", 0., reason="Pose authority rejected planned sample")
            self._pose, self._velocity, self._acceleration = pose, velocity, acceleration
            active.elapsed = advance
            progress = advance / active.curve.seconds
            residuals = self.kinematics.residuals(active.targets, pose, active.target_order)
            poses = self.state.pose.transforms
            clearances = tuple((c.label, c.clearance(poses)) for c in active.constraints)
            if progress < 1.:
                return self._emit(ident, active.stopping or "executing", progress, residuals, clearances)
            if active.stopping == "pausing":
                active.stopping = None
                active.paused = True
                return self._emit(ident, "paused", progress, residuals, clearances)
            self._active = self._owner = None
            status = "cancelled" if active.stopping == "cancelling" else "reached"
            return self._emit(ident, status, 1., residuals, clearances)

    def _stop(self, owner, kind):
        self._check_owner(owner)
        active = self._active
        if active is None:
            return self._feedback
        ident = active.request.command_id
        if active.paused:
            if kind == "cancelling":
                self._active = self._owner = None
                return self._emit(ident, "cancelled", 1.)
            return self._feedback
        if active.stopping:
            if kind == "cancelling":
                active.stopping = kind
            return self._emit(ident, active.stopping, 0.)
        # Brake in the current direction when a C2, constrained stop can be certified.
        speed = active.request.speed
        for t in (.12, .20, .33, .5, .75, 1.):
            end = self._pose + self._velocity * t / 2. + self._acceleration * t * t / 12.
            curve = Curve.between(self._pose, self._velocity, self._acceleration, end, t)
            if (curve.in_limits(BASE_SPEED_RAD_S * speed, BASE_ACCEL_RAD_S2 * speed)
                    and certify_path(curve, self.kinematics, active.constraints, active.constraint_order)[0]):
                active.curve, active.elapsed = curve, 0.
                break
        # The remainder of the certified curve is a bounded stop if an earlier stop is impossible.
        active.stopping = kind
        return self._emit(ident, kind, 0.)

    def pause(self, owner):
        with self._lock:
            return self._stop(owner, "pausing")

    def cancel(self, owner):
        with self._lock:
            return self._stop(owner, "cancelling")

    def resume(self, owner):
        with self._lock:
            self._check_owner(owner)
            if self._active is None or not self._active.paused:
                raise ValueError("Only a paused movement can resume")
            result = self.submit(owner, self._active.request)
            if result.status == "paused":
                self._active.paused = False
                return self._emit(result.command_id, "accepted", 0., result.residuals)
            return result

    def reset(self, owner):
        """Discard a stopped plan and deterministically restore bind."""
        with self._lock:
            self._check_owner(owner)
            if self._active and not self._active.paused:
                raise ValueError("Pause or cancel and finish braking before reset")
            self._pose = self.kinematics.bind()
            self._velocity = self.kinematics.bind()
            self._acceleration = self.kinematics.bind()
            self._active = self._owner = None
            self._publisher.reset()
            return self._emit(None, "idle", 0.)
