"""Bounded multi-objective IK over the UES-0 canonical skeleton."""
from dataclasses import dataclass
from math import atan2, cos, radians, sin

import numpy as np

from BlackPrince.ues.anatomy import (
    IDENTITY_Q, Transform, dot, inverse, multiply, norm, quaternion, sub, vector,
)
from BlackPrince.ues.motor import FrameGoal, JointGoal, Priority, finite_between, name


AXIS_BOUND_RAD = radians(6)  # Engineering bound about bind, not an anatomical limit.
POSITION_TOL_M = .0005
ORIENTATION_TOL_RAD = radians(.25)
PRIORITY_WEIGHT = {Priority.SAFETY: 4., Priority.INTERACTION: 2., Priority.AMBIENT: 1.}
IDENTITY_P = (0., 0., 0.)


def rotation(values):
    length = norm(values)
    return IDENTITY_Q if length < 1e-12 else (
        *(float(v) * sin(length / 2) / length for v in values), cos(length / 2)
    )


def rotation_vector(value):
    q = quaternion(value)
    if q[3] < 0:
        q = tuple(-v for v in q)
    length = norm(q[:3])
    return IDENTITY_P if length < 1e-12 else (
        tuple(v * 2 * atan2(length, q[3]) / length for v in q[:3])
    )


@dataclass(frozen=True)
class Target:
    """Use a frame objective in rig space or in a named landmark's moving frame."""
    goal: JointGoal | FrameGoal
    chain: tuple[str, ...] = ()
    relative_to: str | None = None
    priority: Priority = Priority.INTERACTION

    def __post_init__(self):
        if not isinstance(self.goal, (JointGoal, FrameGoal)) or not isinstance(self.priority, Priority):
            raise ValueError("Invalid target type or priority")
        if type(self.chain) is not tuple or len(self.chain) > 8:
            raise ValueError("An explicit chain must contain at most eight joint IDs")
        for joint in self.chain:
            name(joint)
        if len(set(self.chain)) != len(self.chain):
            raise ValueError("Duplicate chain joint")
        if self.relative_to is not None:
            name(self.relative_to)
        if isinstance(self.goal, JointGoal) and (self.chain or self.relative_to):
            raise ValueError("A direct local rotation does not take a chain or reference frame")


@dataclass(frozen=True)
class Probe:
    segment: str
    local_point_m: tuple = IDENTITY_P

    def __post_init__(self):
        name(self.segment)
        point = vector(self.local_point_m, 3)
        if norm(point) > 1.:
            raise ValueError("Probe offset exceeds diagnostic envelope")
        object.__setattr__(self, "local_point_m", point)

    def position(self, poses):
        return poses[self.segment].point(self.local_point_m)


@dataclass(frozen=True)
class Plane:
    probe: Probe
    normal: tuple
    offset_m: float
    label: str = "environment plane"

    def __post_init__(self):
        normal = vector(self.normal, 3)
        if not isinstance(self.probe, Probe) or abs(norm(normal) - 1.) > 1e-6:
            raise ValueError("A plane needs a probe and unit normal")
        object.__setattr__(self, "normal", normal)
        object.__setattr__(self, "offset_m", finite_between(self.offset_m, -100., 100.))
        name(self.label)

    @property
    def probes(self):
        return (self.probe,)

    def clearance(self, poses):
        return dot(self.normal, self.probe.position(poses)) - self.offset_m


@dataclass(frozen=True)
class Separation:
    first: Probe
    second: Probe
    distance_m: float
    label: str = "self separation"

    def __post_init__(self):
        if not isinstance(self.first, Probe) or not isinstance(self.second, Probe) or self.first == self.second:
            raise ValueError("Two distinct probes are required")
        object.__setattr__(self, "distance_m", finite_between(self.distance_m, .001, 2.))
        name(self.label)

    @property
    def probes(self):
        return self.first, self.second

    def clearance(self, poses):
        return norm(sub(self.first.position(poses), self.second.position(poses))) - self.distance_m


@dataclass(frozen=True)
class Contact:
    plane: Plane
    point_m: tuple
    chain: tuple[str, ...] = ()

    def __post_init__(self):
        point = vector(self.point_m, 3)
        if not isinstance(self.plane, Plane) or abs(dot(point, self.plane.normal) - self.plane.offset_m) > 1e-6:
            raise ValueError("Contact point must lie on its supplied support plane")
        object.__setattr__(self, "point_m", point)
        self.target  # Validate the chain using the shared objective contract.

    @property
    def target(self):
        probe = self.plane.probe
        return Target(FrameGoal(probe.segment, self.point_m, local_point_m=probe.local_point_m),
                      self.chain, priority=Priority.SAFETY)


@dataclass(frozen=True)
class Residual:
    segment: str
    position_m: float | None
    orientation_rad: float | None

    @property
    def reached(self):
        return ((self.position_m is None or self.position_m <= POSITION_TOL_M)
                and (self.orientation_rad is None or self.orientation_rad <= ORIENTATION_TOL_RAD))


class Kinematics:
    """Use existing rest transforms and NumPy LAPACK for damped least squares.

    The small nonlinear adapter handles bounded steps, diagnostics and chains.
    Its pose evaluation is restricted to ancestors of the relevant joints.
    """
    def __init__(self, anatomy):
        self.anatomy = anatomy
        self.actuators = tuple(key for key in anatomy.segments if key in anatomy.preview)
        self.indices = {key: i for i, key in enumerate(self.actuators)}
        self.paths = {key: (*reversed(tuple(anatomy.ancestors(key))), key)
                      for key in anatomy.segments}
        self.shape = (len(self.actuators), 3)
        self._rest = {key: segment.rest for key, segment in anatomy.segments.items()}

    def bind(self):
        return np.zeros(self.shape)

    def rotations(self, state):
        return {key: rotation(state[i]) for key, i in self.indices.items()}

    def forward(self, state):
        return self.anatomy.fk(self.rotations(state))

    def transform_subset(self, state, order):
        poses = {}
        for key in order:
            local = self._rest[key]
            i = self.indices.get(key)
            if i is not None:
                local = Transform(local.position_m, multiply(local.orientation_xyzw, rotation(state[i])))
            parent = self.anatomy.segments[key].parent
            poses[key] = local if parent is None else poses[parent].compose(local)
        return poses

    def ordered_ancestors(self, keys):
        required = {ancestor for key in keys for ancestor in self.paths[key]}
        return tuple(key for key in self._rest if key in required)

    def configure(self, targets):
        if not targets or len(targets) > 8:
            raise ValueError("Motion needs 1 to 8 objectives")
        direct, frame, indices, keys = set(), set(), set(), set()
        for target in targets:
            if not isinstance(target, Target):
                raise ValueError("Expected a typed Target")
            goal = target.goal
            key = goal.joint
            if key not in self.paths:
                raise ValueError(f"Unknown segment {key}")
            if isinstance(goal, JointGoal):
                if key not in self.indices or key in direct:
                    raise ValueError(f"Unsupported or duplicate direct joint {key}")
                direct.add(key)
                indices.add(self.indices[key])
                continue
            if key in frame or target.relative_to == key:
                raise ValueError(f"Duplicate or self-relative frame objective {key}")
            frame.add(key)
            keys.add(key)
            if target.relative_to is not None:
                if target.relative_to not in self.paths:
                    raise ValueError("Unknown reference frame")
                keys.add(target.relative_to)
            permitted = tuple(key for key in self.paths[key] if key in self.indices)
            chain = target.chain or permitted
            if not chain or any(key not in permitted for key in chain):
                raise ValueError(f"No supported kinematic chain for {key}")
            indices.update(self.indices[key] for key in chain)

        return np.array(sorted(indices), dtype=int), self.ordered_ancestors(keys)

    def _errors(self, targets, state, order):
        poses = self.transform_subset(state, order)
        for item in targets:
            goal = item.goal
            if isinstance(goal, JointGoal):
                q = rotation(state[self.indices[goal.joint]])
                yield item, None, rotation_vector(multiply(goal.orientation_xyzw, inverse(q)))
                continue
            pose = poses[goal.joint]
            point = pose.point(goal.local_point_m)
            orient = pose.orientation_xyzw
            if item.relative_to:
                reference = poses[item.relative_to]
                local = Transform(IDENTITY_P, inverse(reference.orientation_xyzw))
                point = local.point(sub(point, reference.position_m))
                orient = multiply(local.orientation_xyzw, orient)
            yield (item,
                   sub(goal.position_m, point) if goal.position_m is not None else None,
                   rotation_vector(multiply(goal.orientation_xyzw, inverse(orient)))
                   if goal.orientation_xyzw is not None else None)

    def residuals(self, targets, state, order):
        return tuple(Residual(item.goal.joint, None if p is None else norm(p),
                              None if r is None else norm(r))
                     for item, p, r in self._errors(targets, state, order))

    def solve(self, targets, current, preferred):
        rows, order = self.configure(targets)
        starting = current.copy()
        preferred = current if preferred is None else preferred
        starting[rows] = preferred[rows]
        for target in targets:
            if isinstance(target.goal, JointGoal):
                values = rotation_vector(target.goal.orientation_xyzw)
                if max(map(abs, values)) > AXIS_BOUND_RAD + 1e-9:
                    return None, self.residuals(targets, current, order), "joint diagnostic limit"
                starting[self.indices[target.goal.joint]] = values
        if all(isinstance(t.goal, JointGoal) for t in targets):
            return starting, self.residuals(targets, starting, order), ""

        def error(state):
            result = []
            for item, position, orientation in self._errors(targets, state, order):
                weight = PRIORITY_WEIGHT[item.priority]
                if position is not None:
                    result.extend(value * weight * 10. for value in position)
                if orientation is not None:
                    result.extend(value * weight for value in orientation)
            return np.array(result)

        state = starting
        dt = 1e-5
        for _ in range(24):
            residuals = self.residuals(targets, state, order)
            if all(value.reached for value in residuals):
                return state, residuals, ""
            residual = error(state)
            jac = []
            for i in rows:
                for j in range(3):
                    bumped = state.copy()
                    bumped[i, j] += dt
                    jac.append((error(bumped) - residual) / dt)
            regularization = .012
            augmented = np.vstack((np.array(jac).T, np.eye(len(jac)) * regularization))
            rhs = np.concatenate((-residual, (preferred[rows] - state[rows]).reshape(-1) * regularization))
            step = np.linalg.lstsq(augmented, rhs, rcond=None)[0].reshape((-1, 3))
            step = np.clip(step, -.07, .07)
            objective = np.linalg.norm(residual)
            for scale in (1., .5, .25, .125):
                proposal = state.copy()
                proposal[rows] = np.clip(state[rows] + step * scale, -AXIS_BOUND_RAD, AXIS_BOUND_RAD)
                if np.linalg.norm(error(proposal)) < objective - 1e-9:
                    state = proposal
                    break
            else:
                break
        residuals = self.residuals(targets, state, order)
        return (state, residuals, "") if all(r.reached for r in residuals) else (
            None, residuals, "target outside the configured local solution or diagnostics envelope"
        )

    def probe_motion_bound(self, probe, joint_speed_bounds):
        """Conservative speed of a point using bind lengths and angular-speed bounds."""
        path = self.paths[probe.segment]
        reach = norm(probe.local_point_m)
        bound = 0.
        for key in reversed(path):
            i = self.indices.get(key)
            if i is not None:
                bound += reach * np.linalg.norm(joint_speed_bounds[i])
            reach += norm(self._rest[key].position_m)
        return bound
