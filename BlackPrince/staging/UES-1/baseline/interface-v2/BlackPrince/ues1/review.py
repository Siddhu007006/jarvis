"""Engine-checked targets and generated Movement Lab verification cases."""
from dataclasses import dataclass
from math import radians
from uuid import uuid4

from BlackPrince.ues.anatomy import IDENTITY_Q, dot, norm, sub
from BlackPrince.ues.motor import FrameGoal, JointGoal
from .kinematics import AXIS_BOUND_RAD, Contact, Plane, Probe, Target, rotation, rotation_vector
from .motion import Move


# Preserve the original five handles and their configured chains.
HANDLES = {
    "joint.left_hand": ("Left hand", "joint.left_upper_arm", .075),
    "joint.right_hand": ("Right hand", "joint.right_upper_arm", .075),
    "joint.left_foot": ("Left foot", "joint.left_upper_leg", .09),
    "joint.right_foot": ("Right foot", "joint.right_upper_leg", .09),
    "joint.head": ("Head", "joint.neck", .065),
}


@dataclass(frozen=True)
class ReviewCase:
    key: str
    label: str
    observation: str


CASES = (
    ReviewCase("single", "Single target", "Watch one probe reach its verified target."),
    ReviewCase("simultaneous", "Simultaneous targets", "Watch the left hand and right foot move together."),
    ReviewCase("retarget", "Live retargeting", "Watch the active goal change before the first movement finishes."),
    ReviewCase("joint", "Local joint actuation", "Watch the selected joint rotate within the diagnostic range."),
    ReviewCase("controls", "Pause, resume and cancel", "Watch the pose hold, resume, then brake to a stop."),
    ReviewCase("constraint", "Physical constraint", "Watch a crossing get rejected, then see the probe reach the plane."),
    ReviewCase("reset", "Reset to bind", "Watch a joint move and then return to its bind position."),
)
BY_CASE = {case.key: case for case in CASES}


def probe_for(kin, key):
    if key not in kin.indices:
        raise ValueError("This segment is inspection only")
    length = HANDLES[key][2] if key in HANDLES else min(.12, max(.035, kin.anatomy.segments[key].length_m))
    return Probe(key, (0., length, 0.))


def chain_for(kin, key):
    if key in HANDLES:
        return HANDLES[key][1], key
    return (key,)


def positioned_move(kin, bind, points, speed=1., surface="FREE"):
    keys = tuple(key for key, _ in points)
    if len(keys) != len(set(keys)):
        raise ValueError("Select different segments for targets A and B")
    goals, constraints = [], ()
    for index, (key, point) in enumerate(points):
        probe = probe_for(kin, key)
        chain = chain_for(kin, key)
        if index == 0 and surface in ("CLEAR", "CONTACT"):
            height = probe.position(bind)[2] - .015
            plane = Plane(probe, (0., 0., 1.), height, "A diagnostic plane")
            if surface == "CONTACT":
                goals.append(Contact(plane, (point[0], point[1], height), chain))
                continue
            constraints = (plane,)
        goals.append(Target(FrameGoal(key, point, local_point_m=probe.local_point_m), chain))
    return Move(uuid4().hex, tuple(goals), speed, constraints)


def candidate_points(motor, keys, pattern=0):
    """Generate a small endpoint from the current pose, then let the engine decide."""
    kin = motor.kinematics
    candidate = kin.bind()
    for key, i in kin.indices.items():
        candidate[i] = rotation_vector(motor.state.joints[key].orientation_xyzw)
    for index, key in enumerate(keys):
        joint = chain_for(kin, key)[0] if pattern < 4 else key
        axis = (2, 0)[(pattern // 2 + index) % 2]
        value = candidate[kin.indices[joint], axis]
        change = radians(3 if pattern % 2 == 0 else -3)
        # Reverse away from the bound if applying the nominal change would exceed it.
        updated = value + change
        candidate[kin.indices[joint], axis] = updated if abs(updated) <= AXIS_BOUND_RAD else value - change
    order = kin.ordered_ancestors(keys)
    poses = kin.transform_subset(candidate, order)
    return tuple((key, probe_for(kin, key).position(poses)) for key in keys)


def recommend(motor, owner, keys, bind, speed=1., surface="FREE"):
    """Find nontrivial targets jointly certified from the current pose and velocity."""
    kin = motor.kinematics
    if not keys or len(keys) != len(set(keys)):
        raise ValueError("Select one or two distinct supported targets")
    starting = motor.state.pose.transforms
    failure = "No generated target has a certified path from the current pose."
    for pattern in range(8):
        points = candidate_points(motor, keys, pattern)
        if any(norm(sub(point, probe_for(kin, key).position(starting))) < .0008 for key, point in points):
            continue
        move = positioned_move(kin, bind, points, speed, surface)
        verdict = motor.assess(owner, move)
        if verdict.status in ("accepted", "paused"):
            return points, move
        failure = verdict.reason or failure
    raise ValueError(f"Verified target unavailable. {rejection_hint(failure)}")


def joint_example(motor, key, axis, speed):
    kin = motor.kinematics
    if key not in kin.indices:
        raise ValueError("This segment is inspection only")
    current = rotation_vector(motor.state.joints[key].orientation_xyzw)["XYZ".index(axis)]
    degrees = -4. if current > 0. else 4.
    local = tuple(radians(degrees) if component == axis else 0. for component in "XYZ")
    return degrees, Move(uuid4().hex, (Target(JointGoal(key, rotation(local))),), speed)


def diagnostic_envelope(kin, current, key, selected):
    """Outer sphere for the selected chains with other local joints held fixed."""
    variable = {j for target in selected for j in chain_for(kin, target)}
    fixed = {j: state.orientation_xyzw for j, state in current.joints.items() if j not in variable
             and state.orientation_xyzw != IDENTITY_Q}
    coordinates = kin.bind()
    for joint, q in fixed.items():
        if joint in kin.indices:
            coordinates[kin.indices[joint]] = rotation_vector(q)
    target = probe_for(kin, key)
    order = kin.ordered_ancestors((key,))
    center = target.position(kin.transform_subset(coordinates, order))
    # A point moves at most arc length, summed over the affected rotations.
    # The angular bound is the norm of the three diagnostic axis limits.
    axes = kin.bind()
    for joint in variable:
        axes[kin.indices[joint]] = AXIS_BOUND_RAD
    return center, float(kin.probe_motion_bound(target, axes))


def rejection_hint(reason):
    if "different segments" in reason or "distinct" in reason:
        return "Choose different segments for A and B."
    if "stop before" in reason:
        return "Wait for braking to finish, then drag again."
    if "blocked by" in reason or "uncertified clearance" in reason:
        return f"{reason}. Keep the probe on the permitted side of the plane."
    if "current velocity" in reason:
        return "The requested change cannot brake within the current limits. Let the motion settle and retry."
    if "envelope" in reason or "local solution" in reason or "limit" in reason:
        return "No solution in the diagnostic range. Drag toward the center or choose Use Verified Target."
    return reason


class DemoRun:
    """Exercise the real motor with generated objectives, on the Lab's existing clock."""
    def __init__(self, motor, owner, key, segment):
        self.motor, self.owner = motor, owner
        self.case = BY_CASE[key]
        self.segment = segment
        self.status = "running"
        self.phase = "settle"
        self.message = "Waiting for the previous motion to stop"
        self.wait = 0.
        self.elapsed = 0.
        self.events = []
        self.points = ()
        self.contact = None
        self.barrier = None
        self.bind = motor.kinematics.anatomy.fk()
        if motor.active:
            motor.cancel(owner)

    def _record(self, event, feedback):
        self.events.append({"event": event, "feedback": feedback.to_wire()})

    def _move(self, move, label, phase):
        feedback = self.motor.submit(self.owner, move)
        self._record(label, feedback)
        if feedback.status != "accepted":
            raise ValueError(rejection_hint(feedback.reason) or f"Unexpected {feedback.status}")
        self.phase = phase
        self.message = label

    def _recommend(self, keys, label, phase, speed=1.):
        self.points, move = recommend(self.motor, self.owner, keys, self.bind, speed)
        self.contact = None
        self._move(move, label, phase)

    def _start(self):
        self.motor.reset(self.owner)
        key = self.case.key
        if key in ("joint", "reset", "controls"):
            speed = .42 if key == "controls" else .85
            _, move = joint_example(self.motor, self.segment, "X", speed)
            self._move(move, "Moving the selected joint", "controls_start" if key == "controls" else "finish")
        elif key == "constraint":
            self._constraint()
        else:
            keys = ("joint.left_hand", "joint.right_foot") if key == "simultaneous" else (self.segment,)
            self._recommend(keys, "Following verified targets", "retarget_start" if key == "retarget" else "finish",
                            .40 if key == "retarget" else .85)

    def _constraint(self):
        kin = self.motor.kinematics
        key = "joint.left_hand"
        self.points, move = recommend(self.motor, self.owner, (key,), self.bind)
        _, end = self.points[0]
        probe = probe_for(kin, key)
        normal = sub(probe.position(self.bind), end)
        normal = tuple(v / norm(normal) for v in normal)
        boundary = dot(normal, end)
        wall = Plane(probe, normal, boundary + .5 * norm(sub(probe.position(self.bind), end)), "test barrier")
        blocked = self.motor.submit(self.owner, Move(uuid4().hex, move.objectives, constraints=(wall,)))
        self._record("Blocked crossing", blocked)
        if blocked.status != "unreachable" or "test barrier" not in blocked.reason:
            raise ValueError("Plane crossing did not produce the expected refusal")
        self.contact = Plane(probe, normal, boundary, "demo contact plane")
        self.barrier = wall
        self.phase, self.wait = "blocked", .45
        self.message = "Crossing refused. Next the probe will approach a reachable plane."

    def advance(self, feedback, elapsed):
        if self.status != "running":
            return
        self.elapsed += elapsed
        try:
            if self.elapsed > 18.:
                raise ValueError("Demonstration timed out before its expected motor status")
            if self.phase == "settle" and not self.motor.active:
                self._start()
            elif self.phase == "blocked":
                self.wait -= elapsed
                if self.wait <= 0.:
                    _, point = self.points[0]
                    goal = Contact(self.contact, point, chain_for(self.motor.kinematics, "joint.left_hand"))
                    self._move(Move(uuid4().hex, (goal,), .75), "Approaching contact plane", "finish")
            elif feedback.status == "failed":
                raise ValueError(feedback.reason or "Motor execution failed")
            elif self.phase == "retarget_start" and feedback.status == "executing" and feedback.progress >= .15:
                self._recommend((self.segment,), "Updating the target while moving", "finish", .8)
            elif self.phase == "controls_start" and feedback.status == "executing" and feedback.progress >= .15:
                self._record("Pause requested", self.motor.pause(self.owner))
                self.phase, self.message = "brake", "Braking before pause"
            elif self.phase == "brake" and feedback.status == "paused":
                self._record("Pose held", feedback)
                self.phase, self.message, self.wait = "hold", "Paused pose held", .33
            elif self.phase == "hold":
                self.wait -= elapsed
                if self.wait <= 0.:
                    resumed = self.motor.resume(self.owner)
                    self._record("Resumed", resumed)
                    if resumed.status != "accepted":
                        raise ValueError(rejection_hint(resumed.reason))
                    self.phase, self.message = "cancel_next", "Resumed motion"
            elif self.phase == "cancel_next" and feedback.status == "executing" and feedback.progress >= .18:
                self._record("Cancel requested", self.motor.cancel(self.owner))
                self.phase, self.message = "cancelled", "Braking before cancellation"
            elif self.phase == "cancelled" and feedback.status == "cancelled":
                self._finish(feedback)
            elif self.phase == "finish" and feedback.status == "reached":
                if self.case.key == "reset":
                    self._record("Moved away from bind", feedback)
                    self._finish(self.motor.reset(self.owner))
                else:
                    self._finish(feedback)
        except (ValueError, PermissionError) as exc:
            self.status, self.message = "failed", str(exc)
            if self.motor.active:
                self.motor.cancel(self.owner)

    def _finish(self, feedback):
        self._record("Demonstration complete", feedback)
        self.status = "complete"
        self.message = "Demo complete. Record your visual verdict."
