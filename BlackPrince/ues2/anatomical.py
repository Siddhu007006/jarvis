"""Versioned anatomical diagnostic charts over the existing UES-1 motor.

The local small-angle chart and coupling are affine. A validated rest-to-rest
quintic move stays on its joint-space line, so every specimen remains inside
the same convex region between ticks.
"""
from dataclasses import dataclass
from math import radians
from uuid import uuid4

from BlackPrince.ues.anatomy import dot, norm, vector
from BlackPrince.ues.motor import JointGoal, finite_between, name
from BlackPrince.ues1.kinematics import AXIS_BOUND_RAD, Target, rotation, rotation_vector
from BlackPrince.ues1.motion import BASE_ACCEL_RAD_S2, BASE_SPEED_RAD_S, Move

EPS = 1e-7
SCHEMA = "mk37.ues2.anatomical_move/1"


@dataclass(frozen=True)
class Channel:
    key: str
    name: str
    joint: str
    local_axis: tuple
    active_rad: tuple = (-radians(4), radians(4))
    passive_rad: tuple | None = (-radians(6), radians(6))
    velocity_rad_s: float = .32
    acceleration_rad_s2: float = 1.25
    neutral_rad: float = 0.
    preferred_rad: float = 0.

    def __post_init__(self):
        for value in (self.key,self.name,self.joint):
            name(value)
        axis = vector(self.local_axis,3)
        if abs(norm(axis)-1.)>EPS:
            raise ValueError("An anatomical axis must be a unit direction")
        limits = vector(self.active_rad,2)
        limits_passive = None if self.passive_rad is None else vector(self.passive_rad,2)
        if limits[0]>=limits[1] or max(map(abs,limits))>AXIS_BOUND_RAD+EPS:
            raise ValueError("Active range exceeds the diagnostic envelope")
        if limits_passive is not None and not (limits_passive[0]<=limits[0]<limits[1]<=limits_passive[1]):
            raise ValueError("Passive reference must contain active range")
        for value in (self.neutral_rad,self.preferred_rad):
            finite_between(value,*limits)
        finite_between(self.velocity_rad_s,.15*BASE_SPEED_RAD_S,1.5*BASE_SPEED_RAD_S)
        finite_between(self.acceleration_rad_s2,.15*BASE_ACCEL_RAD_S2,1.5*BASE_ACCEL_RAD_S2)
        object.__setattr__(self,"local_axis",axis)
        object.__setattr__(self,"active_rad",limits)
        object.__setattr__(self,"passive_rad",limits_passive)


@dataclass(frozen=True)
class Coupling:
    source: str
    joint: str
    local_axis: tuple
    fraction: float

    def __post_init__(self):
        name(self.source)
        name(self.joint)
        axis = vector(self.local_axis,3)
        if abs(norm(axis)-1.)>EPS:
            raise ValueError("Coupled axis must be a unit direction")
        object.__setattr__(self,"local_axis",axis)
        finite_between(self.fraction,-1.,1.)


@dataclass(frozen=True)
class RangeBudget:
    """Convex pose-dependent bound: sum(abs(channel / scale)) <= 1."""
    channels: tuple

    def __post_init__(self):
        if type(self.channels) is not tuple or len(self.channels)<2 or len({k for k,_ in self.channels})!=len(self.channels):
            raise ValueError("A dependent range must identify different channels")
        for key,scale in self.channels:
            name(key)
            finite_between(scale,EPS,2*AXIS_BOUND_RAD)

    def usable(self, key, values):
        scale = dict(self.channels).get(key)
        if scale is None:
            return float("inf")
        used = sum(abs(values[k])/s for k,s in self.channels if k!=key)
        return max(0.,1.-used)*scale

    def permits(self, values):
        return sum(abs(values[k])/scale for k,scale in self.channels)<=1.+EPS


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    region: str
    side: str
    channels: tuple[Channel,...]
    couplings: tuple[Coupling,...] = ()
    ranges: tuple[RangeBudget,...] = ()
    qualification: str = "EXPERIMENTAL DIAGNOSTIC"

    def __post_init__(self):
        if not self.channels or self.side not in ("left","right","midline") or self.qualification!="EXPERIMENTAL DIAGNOSTIC":
            raise ValueError("Accepted proof profiles must be non-production")
        axes = self.axes
        if len(axes)!=len(self.channels):
            raise ValueError("Duplicate motion channel")
        for a in self.channels:
            for b in self.channels:
                if a.key!=b.key and a.joint==b.joint and abs(dot(a.local_axis,b.local_axis))>EPS:
                    raise ValueError("Axes sharing a bone must be orthogonal")
        primary = {axis.joint for axis in self.channels}
        if any(link.source not in axes or link.joint in primary for link in self.couplings):
            raise ValueError("A linear coupling must target a supporting segment")
        if any(key not in axes for rule in self.ranges for key,_ in rule.channels):
            raise ValueError("A range rule references an unsupported channel")
        self.compose(self.neutral)
        self.compose(self.preferred)

    @property
    def axes(self):
        return {a.key:a for a in self.channels}

    @property
    def neutral(self):
        return {a.key:a.neutral_rad for a in self.channels}

    @property
    def preferred(self):
        return {a.key:a.preferred_rad for a in self.channels}

    @property
    def joints(self):
        return frozenset(a.joint for a in (*self.channels,*self.couplings))

    def compose(self, values):
        if values.keys()!=self.axes.keys():
            raise ValueError(f"{self.label}: exact supported channels required")
        for channel in self.channels:
            finite_between(values[channel.key],*channel.active_rad)
        if any(not rule.permits(values) for rule in self.ranges):
            raise ValueError(f"{self.label}: pose-dependent range is exhausted")
        local = {key:[0.]*3 for key in sorted(self.joints)}
        for channel in self.channels:
            for i,value in enumerate(channel.local_axis):
                local[channel.joint][i] += value*values[channel.key]
        for link in self.couplings:
            for i,value in enumerate(link.local_axis):
                local[link.joint][i] += value*values[link.source]*link.fraction
        if any(max(map(abs,v))>AXIS_BOUND_RAD+EPS for v in local.values()):
            raise ValueError("Anatomical coordinates exceed the verified UES-1 envelope")
        return local

    def decode(self, snapshot):
        observed = {key:rotation_vector(snapshot.joints[key].orientation_xyzw) for key in self.joints}
        values = {a.key:dot(observed[a.joint],a.local_axis) for a in self.channels}
        # Remove boundary roundoff from quaternion projection.
        values = {a.key:max(a.active_rad[0],min(a.active_rad[1],values[a.key]))
                  if a.active_rad[0]-EPS<=values[a.key]<=a.active_rad[1]+EPS else values[a.key]
                  for a in self.channels}
        expected = self.compose(values)
        if any(norm(tuple(a-b for a,b in zip(observed[k],expected[k])))>EPS for k in observed):
            raise ValueError(f"{self.label}: current pose is outside the coordinate profile. Reset to bind.")
        return values

    def remaining(self, key, values):
        axis = self.axes[key]
        cap = min((rule.usable(key,values) for rule in self.ranges),default=float("inf"))
        return max(axis.active_rad[0],-cap),min(axis.active_rad[1],cap)


def templates(anatomy):
    """The calibration identifiers correspond to the saved bind and thumb landmarks."""
    profiles = {}
    bind = anatomy.fk()
    for side,sign in (("left",1.),("right",-1.)):
        wrist = f"joint.{side}_hand"
        foot = f"joint.{side}_foot"
        thumb = bind[f"joint.{side}_thumb_metacarpal"]
        if sign*bind[wrist].position_m[0]<=0 or thumb.position_m[1]>=bind[wrist].position_m[1]:
            raise ValueError("Pinned wrist/side landmark does not match the diagnostic calibration")
        profile = Profile(f"{side}_wrist",f"{side.title()} wrist","hand",side,(
            Channel("flexion","Flexion / extension",wrist,(-1.,0.,0.)),
            Channel("deviation","Radial / ulnar deviation",wrist,(0.,0.,-sign)),
        ),ranges=(RangeBudget((("flexion",radians(5)),("deviation",radians(5)))),))
        profiles[profile.key]=profile
        profile = Profile(f"{side}_ankle",f"{side.title()} ankle","foot",side,(
            Channel("dorsiflexion","Dorsiflexion / plantarflexion",foot,(-1.,0.,0.)),
        ))
        profiles[profile.key]=profile
    profiles["cervical"]=Profile("cervical","Cervical support","neck_head","midline",(
        Channel("flexion","Flexion / extension","joint.neck",(1.,0.,0.)),
        Channel("lateral_bend","Lateral bend","joint.neck",(0.,0.,1.)),
        Channel("axial_rotation","Axial rotation","joint.neck",(0.,1.,0.)),
    ),couplings=(Coupling("flexion","joint.head",(1.,0.,0.),.25),),
      ranges=(RangeBudget((("flexion",radians(6)),("lateral_bend",radians(6)))),))
    if any(not profile.joints<=anatomy.preview for profile in profiles.values()):
        raise ValueError("Profile uses an unsupported canonical actuator")
    return profiles


@dataclass(frozen=True)
class AnatomicalMove:
    command_id: str
    targets: tuple
    speed: float=1.
    schema: str=SCHEMA

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or set(data)!={"schema","command_id","targets","speed","angular_unit"}
                or data["angular_unit"]!="rad" or type(data["targets"]) is not dict):
            raise ValueError("Expected an anatomical move with radians")
        if any(type(value) is not dict for value in data["targets"].values()):
            raise ValueError("Every profile needs a channel mapping")
        return cls(data["command_id"],tuple((key,tuple(values.items()))
                   for key,values in data["targets"].items()),data["speed"],data["schema"])

    def compile(self, motor, profiles, *, constraints=()):
        name(self.command_id)
        if self.schema!=SCHEMA or type(self.targets) is not tuple or not self.targets:
            raise ValueError("Invalid anatomical move version or targets")
        if motor.active:
            raise ValueError("Anatomical profile moves must start at rest")
        speed = finite_between(self.speed,.15,1.5)
        rotations,preferred = {},{}
        for key,axes in self.targets:
            if key not in profiles:
                raise ValueError(f"Unsupported anatomical profile: {key}")
            if type(axes) is not tuple or len(axes)!=len(dict(axes)):
                raise ValueError("Invalid or repeated anatomical channels")
            profile = profiles[key]
            profile.decode(motor.state)
            local = profile.compose(dict(axes))
            if rotations.keys() & local.keys():
                raise ValueError("Different profiles cannot write the same joint")
            rotations.update(local)
            preferred.update(profile.compose(profile.preferred))
            # A supporting bone's limits are also covered by the base motor.
            speed = min(speed,*(a.velocity_rad_s/BASE_SPEED_RAD_S for a in profile.channels),
                        *(a.acceleration_rad_s2/BASE_ACCEL_RAD_S2 for a in profile.channels))
        goals = tuple(Target(JointGoal(k,rotation(v))) for k,v in rotations.items())
        return Move(self.command_id,goals,speed,constraints=constraints,
                    preferred=tuple(JointGoal(k,rotation(v)) for k,v in preferred.items()))


def requested(profile, values, *, speed=1.):
    return AnatomicalMove(uuid4().hex,((profile.key,tuple(values.items())),),speed)


def feedback(profile,snapshot):
    values = profile.decode(snapshot)
    return {"schema":"mk37.ues2.anatomical_feedback/1","profile":profile.key,
            "pose_revision":snapshot.revision,"status":profile.qualification,"units":"rad",
            "angles":values,"remaining":{k:profile.remaining(k,values) for k in values}}


def sweep(profile, channels):
    """Generate independent and combined legal targets without timeline animation."""
    keys = tuple(channels)
    if not keys or any(k not in profile.axes for k in keys):
        raise ValueError("Choose a supported sweep channel")
    amplitudes = {k: .70*min(-profile.axes[k].active_rad[0],profile.axes[k].active_rad[1]) / len(keys)
                  for k in keys}
    for multiplier in (1.,.4,-.65,-1.,0.):
        pose = dict(profile.neutral)
        pose.update({key:amplitudes[key]*multiplier for key in keys})
        profile.compose(pose)
        yield pose
