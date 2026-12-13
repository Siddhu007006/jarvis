"""Single-owner, renderer-independent UES-0 preview motor."""
from dataclasses import dataclass
from enum import Enum
from math import acos, cos, isfinite, radians, sin
from threading import RLock
from time import monotonic_ns
from types import MappingProxyType

from .anatomy import (
    IDENTITY_Q, Transform, cross, dot, inverse, multiply, norm, quaternion, rotate, sub, vector,
)

COMMAND_SCHEMA = "mk37.ues.command/1"
STATE_SCHEMA = "mk37.ues.state/1"
# Engineering control excursion for this proof. It is never an anatomical limit.
PREVIEW_EXCURSION_RAD = radians(12)
POSITION_TOL_M = 2e-5
ORIENTATION_TOL_RAD = 2e-5


class Status(str, Enum):
    ACCEPTED = "accepted"
    EXECUTING = "executing"
    REACHED = "reached"
    LIMITED = "limited"
    UNREACHABLE = "unreachable"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Priority(str, Enum):
    SAFETY = "safety"
    INTERACTION = "interaction"
    AMBIENT = "ambient"


def name(value):
    if type(value) is not str or not value.strip() or len(value)>128:
        raise ValueError("Expected a bounded nonempty identifier")
    return value


@dataclass(frozen=True)
class JointGoal:
    joint: str
    orientation_xyzw: tuple

    def __post_init__(self):
        name(self.joint)
        object.__setattr__(self,"orientation_xyzw",quaternion(self.orientation_xyzw))


@dataclass(frozen=True)
class FrameGoal:
    joint: str
    position_m: tuple | None = None
    orientation_xyzw: tuple | None = None
    local_point_m: tuple = (0.,0.,0.)

    def __post_init__(self):
        name(self.joint)
        if self.position_m is None and self.orientation_xyzw is None:
            raise ValueError("A frame goal needs position and/or orientation")
        if self.position_m is not None:
            p = vector(self.position_m,3)
            if any(abs(x)>100. for x in p):
                raise ValueError("Position outside the preview frame contract")
            object.__setattr__(self,"position_m",p)
        if self.orientation_xyzw is not None:
            object.__setattr__(self,"orientation_xyzw",quaternion(self.orientation_xyzw))
        point = vector(self.local_point_m,3)
        if norm(point)>1.:
            raise ValueError("Local point exceeds the engineering preview envelope")
        object.__setattr__(self,"local_point_m",point)


def finite_between(v, lo, hi):
    value, = vector([v],1)
    if not lo<=value<=hi:
        raise ValueError("Objective parameter is outside its wire range")
    return value


@dataclass(frozen=True)
class ReservedGoal:
    """Typed shape of a future objective. The UES-0 motor refuses execution."""
    kind: str
    subject: str
    parameters: dict

    def __post_init__(self):
        validators = {
            "contact":{"landmark":name,"surface":name,"point_m":lambda p:vector(p,3),
                       "normal":lambda n:vector(n,3),"tolerance_m":lambda t:finite_between(t,1e-9,10.)},
            "relative":{"reference_segment":name,"offset_m":lambda p:vector(p,3),"orientation_xyzw":quaternion},
            "posture":{"reference_pose":name,"weight":lambda w:finite_between(w,0.,1.)},
            "expression":{"weight":lambda w:finite_between(w,0.,1.)},
            "physical_constraint":{"constraint_type":name,"target_id":name},
        }
        name(self.subject)
        schema = validators.get(self.kind)
        if schema is None or type(self.parameters) is not dict or self.parameters.keys()!=schema.keys():
            raise ValueError("Invalid reserved objective parameters")
        values = {key:schema[key](value) for key,value in self.parameters.items()}
        if self.kind=="contact" and abs(norm(values["normal"])-1.)>2e-5:
            raise ValueError("Contact normal must be a unit vector")
        if self.kind=="physical_constraint" and values["constraint_type"] not in {"joint_limit","no_penetration","support"}:
            raise ValueError("Unknown physical constraint")
        object.__setattr__(self,"parameters",MappingProxyType(values))

@dataclass(frozen=True)
class Command:
    command_id: str
    objectives: tuple
    priority: Priority = Priority.INTERACTION
    schema: str = COMMAND_SCHEMA

    def __post_init__(self):
        name(self.command_id)
        if self.schema!=COMMAND_SCHEMA or not isinstance(self.priority,Priority):
            raise ValueError("Unknown command schema or priority")
        if type(self.objectives) is not tuple or not 1<=len(self.objectives)<=24:
            raise ValueError("A command needs 1 to 24 immutable objectives")
        if any(not isinstance(goal,(JointGoal,FrameGoal,ReservedGoal)) for goal in self.objectives):
            raise ValueError("Unknown objective type")

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or set(data)!={"schema","frame","command_id","priority","objectives"}
                or data["frame"]!="rig_m" or type(data["objectives"]) is not list):
            raise ValueError("Invalid command envelope or coordinate frame")
        objectives = []
        for payload in data["objectives"]:
            if type(payload) is not dict:
                raise ValueError("Invalid objective envelope")
            goal = payload.copy()
            kind = goal.pop("kind",None)
            try:
                if kind=="joint":
                    objective = JointGoal(**goal)
                elif kind=="frame":
                    objective = FrameGoal(**goal)
                elif kind in {"contact","relative","posture","expression","physical_constraint"}:
                    objective = ReservedGoal(kind,**goal)
                else:
                    raise ValueError("Unknown objective kind")
            except (KeyError,TypeError) as exc:
                raise ValueError("Invalid objective fields") from exc
            objectives.append(objective)
        return cls(data["command_id"],tuple(objectives),Priority(data["priority"]),data["schema"])


@dataclass(frozen=True)
class JointState:
    orientation_xyzw: tuple


@dataclass(frozen=True)
class PoseState:
    transforms: MappingProxyType


@dataclass(frozen=True)
class BodyState:
    revision: int
    sampled_ns: int
    joints: MappingProxyType
    pose: PoseState
    schema: str = STATE_SCHEMA
    frame: str = "rig_m"

    def to_wire(self):
        return {"schema":self.schema,"frame":self.frame,"revision":self.revision,"sampled_ns":self.sampled_ns,
                "joints":{k:{"orientation_xyzw":list(v.orientation_xyzw)} for k,v in self.joints.items()},
                "pose":{k:{"position_m":list(v.position_m),"orientation_xyzw":list(v.orientation_xyzw)}
                        for k,v in self.pose.transforms.items()}}


@dataclass(frozen=True)
class Result:
    command_id: str
    status: Status
    timestamp_ns: int
    revision: int
    details: tuple = ()

    def to_wire(self):
        return {"schema":"mk37.ues.execution/1","command_id":self.command_id,"status":self.status.value,
                "timestamp_ns":self.timestamp_ns,"revision":self.revision,
                "messages":[x for x in self.details if isinstance(x,str)],
                "residuals":[{"joint":x[0],"position_error_m":x[1],"orientation_error_rad":x[2]}
                             for x in self.details if isinstance(x,tuple)]}


@dataclass(frozen=True)
class ControlAction:
    operation: str
    command_id: str | None
    schema: str = "mk37.ues.action/1"

    def __post_init__(self):
        if self.schema!="mk37.ues.action/1" or self.operation not in ("cancel","reset"):
            raise ValueError("Unknown execution action")
        if self.operation=="cancel":
            name(self.command_id)
        elif self.command_id is not None:
            raise ValueError("Reset refers to the body, not a command")

    @classmethod
    def from_wire(cls, payload):
        if type(payload) is not dict or payload.keys()!={"schema","operation","command_id"}:
            raise ValueError("Invalid execution action envelope")
        return cls(**payload)


def angle(a,b=IDENTITY_Q):
    return 2*acos(min(1.,abs(dot(a,b))))


def bounded_delta(delta):
    delta = quaternion(delta)
    if delta[3]<0.:
        delta = tuple(-x for x in delta)
    distance = angle(delta)
    if distance<=PREVIEW_EXCURSION_RAD:
        return delta,False
    ratio = sin(PREVIEW_EXCURSION_RAD/2)/sin(distance/2)
    return (*(x*ratio for x in delta[:3]),cos(PREVIEW_EXCURSION_RAD/2)),True


def shortest_rotation(before,after):
    n1,n2 = norm(before),norm(after)
    if min(n1,n2)<1e-9:
        return None
    a,b = tuple(x/n1 for x in before),tuple(x/n2 for x in after)
    w = 1.+dot(a,b)
    if w<1e-10:
        guide = (1.,0.,0.) if abs(a[0])<.8 else (0.,1.,0.)
        v = cross(a,guide)
        return (*(x/norm(v) for x in v),0.)
    raw = (*cross(a,b),w)
    return tuple(x/norm(raw) for x in raw)


class ReferenceBackend:
    """Rigid FK and a closed-form rotation of one segment per objective.

    Each position objective addresses a point fixed on the requested segment.
    There is no chain IK, translation, contact solving, or dynamic integration.
    """
    def __init__(self, anatomy):
        self.anatomy = anatomy

    def solve(self, command, current):
        candidate = {joint:state.orientation_xyzw for joint,state in current.joints.items()
                     if state.orientation_xyzw!=IDENTITY_Q}
        requested = []
        limited = False
        for goal in command.objectives:
            segment = self.anatomy.segments[goal.joint]
            if isinstance(goal,JointGoal):
                desired = goal.orientation_xyzw
            else:
                rest = segment.rest
                origin = (current.pose.transforms[segment.parent].compose(rest) if segment.parent else rest)
                if goal.orientation_xyzw is not None:
                    desired = multiply(inverse(origin.orientation_xyzw),goal.orientation_xyzw)
                else:
                    direction = rotate(inverse(origin.orientation_xyzw),sub(goal.position_m,origin.position_m))
                    if abs(norm(direction)-norm(goal.local_point_m))>POSITION_TOL_M:
                        return Status.UNREACHABLE,None,(f"{goal.joint}: fixed pivot and local-point radius",)
                    if norm(goal.local_point_m)<1e-9:
                        desired = current.joints[goal.joint].orientation_xyzw
                    else:
                        desired = shortest_rotation(goal.local_point_m,direction)
                        if desired is None:
                            return Status.UNREACHABLE,None,(f"{goal.joint}: undefined goal direction",)
                if goal.position_m is not None:
                    ideal = origin.compose(Transform((0.,0.,0.),desired)).point(goal.local_point_m)
                    if norm(sub(ideal,goal.position_m))>POSITION_TOL_M:
                        return Status.UNREACHABLE,None,(f"{goal.joint}: incompatible position and orientation",)
            proposal,cut = bounded_delta(desired)
            candidate[goal.joint] = proposal
            limited |= cut
            requested.append((goal,desired))
        poses = self.anatomy.fk(candidate)
        evidence = []
        for goal,desired in requested:
            angular = angle(candidate[goal.joint],desired)
            residual = (norm(sub(poses[goal.joint].point(goal.local_point_m),goal.position_m))
                        if isinstance(goal,FrameGoal) and goal.position_m is not None else None)
            evidence.append((goal.joint,residual,angular))
        return Status.LIMITED if limited else Status.REACHED,candidate,tuple(evidence)


class Motor:
    """One active command, one principal, one atomic pose publication."""
    def __init__(self, anatomy, *, backend=None, clock=monotonic_ns):
        self.anatomy = anatomy
        self._backend = backend if backend is not None else ReferenceBackend(anatomy)
        self._clock = clock
        self._lock = RLock()
        self._active = None
        self._status = None
        self._solving = None
        self._state = self._snapshot({},0)

    def _snapshot(self, rotations, revision):
        pose = PoseState(self.anatomy.fk(rotations))
        joints = MappingProxyType({key:JointState(rotations.get(key,IDENTITY_Q)) for key in self.anatomy.segments})
        return BodyState(revision,self._clock(),joints,pose)

    @property
    def state(self):
        with self._lock:
            return self._state

    def _feedback(self, command, status, details=()):
        return Result(command.command_id,status,self._clock(),self._state.revision,details)

    def _validate(self,command):
        if not isinstance(command,Command):
            raise ValueError("Submit a versioned Command")
        changed = set()
        for goal in command.objectives:
            if isinstance(goal,ReservedGoal):
                raise ValueError(f"{goal.kind} objectives are reserved in UES-0")
            if goal.joint not in self.anatomy.segments:
                raise ValueError(f"Unknown canonical segment {goal.joint}")
            if goal.joint not in self.anatomy.preview:
                raise ValueError(f"Segment has no preview actuator: {goal.joint}")
            if goal.joint in changed:
                raise ValueError(f"Multiple writers for {goal.joint}")
            changed.add(goal.joint)
        for goal in command.objectives:
            if isinstance(goal,FrameGoal) and changed.intersection(self.anatomy.ancestors(goal.joint)):
                raise ValueError("A frame objective overlaps a moving ancestor")

    def submit(self, owner, command):
        name(owner)
        with self._lock:
            if self._active is not None:
                raise PermissionError("A command already owns the pose pipeline")
            self._validate(command)
            self._active = (owner,command)
            self._status = Status.ACCEPTED
            return self._feedback(command,self._status)

    def _assert_owner(self, owner, command_id):
        if self._active is None or self._active[0]!=owner or self._active[1].command_id!=command_id:
            raise PermissionError("Caller does not own this active command")
        return self._active[1]

    def begin(self, owner, command_id):
        with self._lock:
            command = self._assert_owner(owner,command_id)
            if self._status!=Status.ACCEPTED:
                raise ValueError("Only an accepted command can begin")
            self._status = Status.EXECUTING
            return self._feedback(command,self._status)

    def cancel(self, owner, command_id):
        with self._lock:
            command = self._assert_owner(owner,command_id)
            self._active = self._status = None
            return self._feedback(command,Status.CANCELLED)

    def finish(self, owner, command_id):
        with self._lock:
            command = self._assert_owner(owner,command_id)
            if self._status!=Status.EXECUTING:
                raise ValueError("Only an executing command may finish")
            before = self._state
            lease = self._active
            if self._solving is lease:
                raise PermissionError("The active command already has a solver")
            self._solving = lease
        try:
            status, rotations, details = self._backend.solve(command,before)
            if status in (Status.REACHED,Status.LIMITED):
                previous = {key:joint.orientation_xyzw for key,joint in before.joints.items()
                            if joint.orientation_xyzw!=IDENTITY_Q}
                requested = {goal.joint for goal in command.objectives}
                if any(rotations.get(k,IDENTITY_Q)!=previous.get(k,IDENTITY_Q)
                       for k in (rotations.keys()|previous.keys())-requested):
                    raise ValueError("Backend attempted a write outside its command")
                rotations = {k:quaternion(q) for k,q in rotations.items()}
                if any(angle(q)>PREVIEW_EXCURSION_RAD+1e-8 for q in rotations.values()):
                    raise ValueError("Backend exceeded the preview bound")
                after = self._snapshot(rotations,before.revision+1)
            elif status==Status.UNREACHABLE and rotations is None:
                after = None
            else:
                raise ValueError("Invalid backend outcome")
        except Exception as exc:
            status,details,after = Status.FAILED,(type(exc).__name__,),None
        with self._lock:
            if self._solving is lease:
                self._solving = None
            if self._active is not lease:
                return self._feedback(command,Status.CANCELLED)
            if after is not None:
                self._state = after
            self._active = self._status = None
            return self._feedback(command,status,details)

    def control(self, owner, action):
        name(owner)
        if not isinstance(action,ControlAction):
            raise ValueError("Use a versioned ControlAction")
        return self.cancel(owner,action.command_id) if action.operation=="cancel" else self.reset()

    def reset(self):
        with self._lock:
            if self._active is not None:
                raise PermissionError("Cancel the active command before reset")
            self._state = self._snapshot({},self._state.revision+1)
            return self._state

