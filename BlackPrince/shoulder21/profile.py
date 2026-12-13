"""Bilateral shoulder chart evaluated by the unchanged UES motor publisher."""
from dataclasses import asdict,dataclass
from math import acos,cos,degrees,radians,sin
from types import MappingProxyType
from uuid import uuid4

from BlackPrince.ues.anatomy import IDENTITY_Q,Transform,dot,inverse,multiply,rotate
from BlackPrince.ues.motor import JointGoal,finite_between,shortest_rotation
from BlackPrince.ues1.kinematics import AXIS_BOUND_RAD,Target,rotation,rotation_vector
from BlackPrince.ues1.motion import Move,ContinuousMotor

SIDES=("left","right")
SCHEMA="mk37.ues2.shoulder_move/1"
FIELDS=("elevation_deg","plane_deg","external_deg","girdle_lift_deg","girdle_forward_deg","girdle_roll_deg")
# Engineering chart of the supplied model. 0 elevation is arm-down; bind is 90.
# Extension beyond the coronal plane and near-overhead roll have tighter caps.
LIMITS=((25.,160.),(-12.,120.),(-30.,30.),(-7.,7.),(-9.,9.),(-8.,8.))
BIND=(90.,90.,0.,0.,0.,0.)
SCALE=(70.,102.,30.,7.,9.,8.)
EPS=1e-7
X,Y,Z=(1.,0.,0.),(0.,1.,0.),(0.,0.,1.)


def key(side,part):
    return f"joint.{side}_{part}"


def smooth(x):
    u=max(0.,min(1.,x))
    return u*u*(3.-2.*u)


def about(axis,angle):
    return rotation(tuple(radians(angle)*v for v in axis))


def physical_local(parent,rest,desired):
    return multiply(inverse(multiply(parent,rest)),desired)


@dataclass(frozen=True)
class ShoulderGoal:
    elevation_deg: float=90.
    plane_deg: float=90.
    external_deg: float=0.
    girdle_lift_deg: float=0.
    girdle_forward_deg: float=0.
    girdle_roll_deg: float=0.

    def __post_init__(self):
        for name,interval in zip(FIELDS,LIMITS):
            val=getattr(self,name)
            # Decode the exact same closed chart after quaternion round-off.
            if type(val) in (float,int) and val<interval[0] and val>=interval[0]-EPS:
                object.__setattr__(self,name,interval[0])
            elif type(val) in (float,int) and val>interval[1] and val<=interval[1]+EPS:
                object.__setattr__(self,name,interval[1])
            finite_between(getattr(self,name),*interval)
        if self.elevation_deg+2.1*max(0.,self.plane_deg-90.)>160.+EPS:
            raise ValueError("Posterior motion exceeds the elevation-dependent envelope")
        if abs(self.external_deg)+.27*max(0.,self.elevation_deg-110.)>30.+EPS:
            raise ValueError("Axial rotation exceeds the selected elevation's envelope")

    def encode(self):
        values=tuple(AXIS_BOUND_RAD*(getattr(self,n)-b)/s for n,b,s in zip(FIELDS,BIND,SCALE))
        return rotation(values[:3]),rotation(values[3:])

    @classmethod
    def decode(cls, arm, girdle):
        amounts=(*rotation_vector(arm),*rotation_vector(girdle))
        return cls(*(b+s*q/AXIS_BOUND_RAD for b,s,q in zip(BIND,SCALE,amounts)))


@dataclass(frozen=True)
class ShoulderMove:
    left: ShoulderGoal | None=None
    right: ShoulderGoal | None=None
    speed: float=.22
    schema: str=SCHEMA

    @classmethod
    def from_wire(cls,data):
        if type(data) is not dict or set(data)!={"schema","left","right","speed","angle_unit"} or data["angle_unit"]!="deg":
            raise ValueError("Expected a shoulder move in degrees")
        if any(data[k] is not None and (type(data[k]) is not dict or set(data[k])!=set(FIELDS)) for k in SIDES):
            raise ValueError("Expected an explicit anatomical goal for each selected side")
        a,b=(ShoulderGoal(**data[k]) if data[k] is not None else None for k in SIDES)
        return cls(a,b,data["speed"],data["schema"])

    def to_wire(self):
        return {"schema":self.schema,"angle_unit":"deg","speed":self.speed,
                **{k:asdict(getattr(self,k)) if getattr(self,k) else None for k in SIDES}}

    def compile(self,motor):
        if (self.schema!=SCHEMA or not isinstance(motor.kinematics.anatomy,ShoulderAnatomy)
                or motor.active):
            raise ValueError("Use the isolated shoulder profile and start at rest")
        speed=finite_between(self.speed,.15,.32)
        targets=[]
        for side in SIDES:
            pose=getattr(self,side)
            if pose is None:
                continue
            if not isinstance(pose,ShoulderGoal):
                raise ValueError("Expected a bounded shoulder objective")
            a,g=pose.encode()
            targets.extend((Target(JointGoal(key(side,"upper_arm"),a)),Target(JointGoal(key(side,"shoulder"),g))))
        if not targets:
            raise ValueError("Select at least one side")
        # UES-1's synchronized rest-to-rest samples are convex combinations of
        # endpoints. All chart envelope inequalities are convex in encoded space.
        return Move(uuid4().hex,tuple(targets),speed)


class ShoulderAnatomy:
    """Read-only physical FK view over four versioned chart coordinate carriers.

    JointState in this isolated profile carries normalized coordinates. PoseState
    always contains physical anatomical FK. Publication and arbitration are
    inherited from the exact UES-1 Motor. Raw coordinate goals stay internal.
    """
    def __init__(self,body, *, coupled=True):
        self.body=body
        self.segments=body.segments
        self.records=body.records
        self.source_sha256=body.source_sha256
        self.preview=frozenset(key(side,part) for side in SIDES for part in ("shoulder","upper_arm"))
        self.bind=body.fk()
        self.coupled=coupled
        self.identity_basis={side:shortest_rotation(X if side=="left" else (-1.,0.,0.),
                              rotate(self.bind[key(side,"upper_arm")].orientation_xyzw,Y))
                             for side in SIDES}
        for side in SIDES:
            if self.segments[key(side,"upper_arm")].parent!=key(side,"shoulder"):
                raise ValueError("Clavicle to humerus binding changed")

    def ancestors(self,joint):
        return self.body.ancestors(joint)

    def decode(self,side,snapshot):
        return ShoulderGoal.decode(snapshot.joints[key(side,"upper_arm")].orientation_xyzw,
                                   snapshot.joints[key(side,"shoulder")].orientation_xyzw)

    def build_shoulder(self,side,goal):
        s=1. if side=="left" else -1.
        clav=self.bind[key(side,"shoulder")]
        hum=self.bind[key(side,"upper_arm")]
        if goal==ShoulderGoal():
            return clav.orientation_xyzw,hum.orientation_xyzw,hum.orientation_xyzw,0.
        e,p=radians(goal.elevation_deg),radians(goal.plane_deg)
        direction=rotate(self.identity_basis[side],(s*sin(p)*sin(e),-cos(p)*sin(e),-cos(e)))
        hill=smooth((goal.elevation_deg-65.)/95.)
        bind_hill=smooth((90.-65.)/95.)
        lateral=.5+.5*sin(p)
        forward=cos(p)
        drive=hill*(.76+.24*lateral)-bind_hill
        if self.coupled:
            lift=goal.girdle_lift_deg+13.*drive
            glide=goal.girdle_forward_deg+7.*hill*forward-3.*drive
            roll=goal.girdle_roll_deg+11.*drive
            scap_up=29.*drive
            scap_yaw=9.*hill*forward
            scap_tilt=15.*drive
        else:
            lift=glide=roll=scap_up=scap_yaw=scap_tilt=0.
        # Rotations about clavicular shaft and thorax anterior/vertical axes.
        clav_q=multiply(about(Z,-s*glide),multiply(about(Y,-s*lift),
                        multiply(about(rotate(clav.orientation_xyzw,Y),s*roll),clav.orientation_xyzw)))
        scap=multiply(about(Z,-s*scap_yaw),multiply(about(X,scap_tilt),
             multiply(about(Y,-s*scap_up),
             multiply(multiply(clav_q,inverse(clav.orientation_xyzw)),hum.orientation_xyzw))))
        # The glenoid frame follows the girdle; relative humeral swing closes
        # the specified thorax direction. Checked over the diagnostic chart.
        # Remove unintended axial transport from the scapula as the humerus
        # moves; only the named axial objective and a bounded overhead bias
        # rotate the humerus about its shaft.
        stable=multiply(shortest_rotation(rotate(hum.orientation_xyzw,Y),direction),hum.orientation_xyzw)
        twist=s*(goal.external_deg+(.18*scap_up if self.coupled else 0.))
        arm=multiply(about(direction,twist),stable)
        return clav_q,scap,arm,scap_up

    def fk(self,rotations=None):
        rotations=rotations or {}
        if not rotations.keys()<=self.preview:
            raise ValueError("Unsupported actuator in shoulder chart")
        if not rotations or all(q==IDENTITY_Q for q in rotations.values()):
            return self.bind
        desired={}
        for side in SIDES:
            clav,arm=key(side,"shoulder"),key(side,"upper_arm")
            goal=ShoulderGoal.decode(rotations.get(arm,IDENTITY_Q),rotations.get(clav,IDENTITY_Q))
            a,_,h,_=self.build_shoulder(side,goal)
            desired[clav],desired[arm]=a,h
        poses={}
        for k,seg in self.segments.items():
            parent=poses[seg.parent] if seg.parent else None
            rest=seg.rest
            if parent is None or (parent==self.bind[seg.parent] and
                                  desired.get(k,self.bind[k].orientation_xyzw)==self.bind[k].orientation_xyzw):
                poses[k]=self.bind[k]
            elif k in desired:
                poses[k]=Transform(parent.point(rest.position_m),desired[k])
            else:
                poses[k]=parent.compose(rest)
        return MappingProxyType(poses)

    def feedback(self,snapshot):
        sides={}
        for side in SIDES:
            goal=self.decode(side,snapshot)
            a,scap,h,up=self.build_shoulder(side,goal)
            measured=degrees(acos(max(-1.,min(1.,-rotate(h,Y)[2]))))
            gh=degrees(acos(max(-1.,min(1.,dot(rotate(h,Y),rotate(scap,Y))))))
            sides[side]={"goal":asdict(goal),"measured_elevation_deg":measured,
                "clavicle_xyzw":a,"virtual_scapula_xyzw":scap,
                "scapular_upward_component_deg":up,"glenoid_to_humerus_axis_angle_deg":gh}
        return {"schema":"mk37.ues2.shoulder_feedback/1","pose_revision":snapshot.revision,
                "qualification":"EXPERIMENTAL","sides":sides}


def engine(body, *, coupled=True):
    return ContinuousMotor(ShoulderAnatomy(body,coupled=coupled))


def generated(plane, *, high=160., axial=0.):
    """Continuous-sweep waypoints sampled in the anatomical chart, not frames."""
    return tuple(ShoulderGoal(e,plane,axial*(1.-.6*smooth((e-100.)/60.)))
                 for e in (40.,75.,105.,135.,high,108.,72.,40.))
