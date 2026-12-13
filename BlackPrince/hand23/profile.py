"""Anatomical charts driven by the existing continuous UES pose publisher."""
from dataclasses import dataclass, replace
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from BlackPrince.arm22.profile import ArmAnatomy, ArmMove, in_plane, unit
from BlackPrince.shoulder21.profile import SIDES, about, key
from BlackPrince.ues.anatomy import IDENTITY_Q, Transform, add, cross, dot, inverse, multiply, rotate, sub
from BlackPrince.ues.motor import JointGoal, finite_between, name
from BlackPrince.ues1.kinematics import AXIS_BOUND_RAD, Kinematics, Target, rotation, rotation_vector
from BlackPrince.ues1.motion import ContinuousMotor, Move

SCHEMA = "mk37.ues2.hand_move/1"
DIGITS = ("index","middle","ring","little")
THUMB = ("thumb_metacarpal","thumb_proximal","thumb_distal")
PARTS = ("proximal","intermediate","distal")
Y = (0.,1.,0.)
ZERO = (0.,0.,0.)
TOL = 1e-7
MAX_JOINT_GOALS = 24
WRIST_LIMITS = ((-50.,58.),(-33.,20.))
PALM_LIMITS = ((0.,24.),(-8.,17.))
FINGER_LIMITS = ((-12.,88.),(-8.,105.),(-10.,73.),(-20.,20.))
THUMB_LIMITS = ((-23.,58.),(-26.,50.),(-20.,60.),(-12.,63.),(-10.,78.))
# A carrier is a private rotation-vector coordinate, never a physical pose.
# 9 per hand plus 6 inherited arm coordinates leave the existing publisher cap intact.
CARRIERS = ("index_proximal","middle_proximal","ring_proximal","little_proximal",
            "index_intermediate","ring_intermediate","hand","thumb_metacarpal","thumb_proximal")


def tuple_limits(values, limits, label):
    if type(values) not in (tuple,list) or len(values)!=len(limits):
        raise ValueError(f"Invalid {label} coordinates")
    bounded = []
    for value,(lo,hi) in zip(values,limits):
        if type(value) in (int,float):
            if lo-TOL<=value<lo:
                value=lo
            if hi<value<=hi+TOL:
                value=hi
        bounded.append(finite_between(value,lo,hi))
    return tuple(bounded)


@dataclass(frozen=True)
class HandGoal:
    wrist: tuple = (0.,0.)
    palm: tuple = (0.,0.)
    fingers: tuple = ((0.,0.,0.,0.),)*4
    thumb: tuple = (0.,0.,0.,0.,0.)

    def __post_init__(self):
        object.__setattr__(self,"wrist",tuple_limits(self.wrist,WRIST_LIMITS,"wrist"))
        # An elliptical envelope bounds combined wrist tilt for each directional quadrant.
        flex,dev = self.wrist
        capacity = lambda value,limits: abs(limits[0] if value<0. else limits[1])
        if (flex/capacity(flex,WRIST_LIMITS[0]))**2+(dev/capacity(dev,WRIST_LIMITS[1]))**2>1.+TOL:
            raise ValueError("Combined wrist flexion and deviation exceed the envelope")
        object.__setattr__(self,"palm",tuple_limits(self.palm,PALM_LIMITS,"palm"))
        if type(self.fingers) not in (tuple,list) or len(self.fingers)!=4:
            raise ValueError("Expected four named finger chains in index-to-little order")
        object.__setattr__(self,"fingers",tuple(tuple_limits(a,FINGER_LIMITS,"finger") for a in self.fingers))
        object.__setattr__(self,"thumb",tuple_limits(self.thumb,THUMB_LIMITS,"thumb"))

    def finger(self, digit, *values):
        a = list(self.fingers)
        a[DIGITS.index(digit)] = values
        return replace(self,fingers=tuple(a))

    def wire(self):
        return {"wrist":self.wrist,"palm":self.palm,"thumb":self.thumb,
                "fingers":dict(zip(DIGITS,self.fingers))}

    @classmethod
    def from_wire(cls, data):
        if (type(data) is not dict or set(data)!={"wrist","palm","thumb","fingers"} or
                type(data["fingers"]) is not dict or set(data["fingers"])!=set(DIGITS)):
            raise ValueError("Expected explicitly named hand coordinates")
        return cls(data["wrist"],data["palm"],[data["fingers"][d] for d in DIGITS],data["thumb"])


def scaled(values, limits):
    return tuple(v*AXIS_BOUND_RAD/max(map(abs,b)) for v,b in zip(values,limits))


def unscaled(values, limits):
    return tuple(v*max(map(abs,b))/AXIS_BOUND_RAD for v,b in zip(values,limits))


def fphysical(values):
    """Tight flexion reduces lateral excursion, preserving independent slider input."""
    f,p,d,s = values
    return f,p,d,s*(1.-.72*max(0.,f)/88.)


def curl(amount, *, splay=0., rest=.12):
    """Build coordinated flexion using tendon-inspired, soft PIP/DIP coupling."""
    c = rest+(1.-rest)*finite_between(amount,0.,1.)
    return tuple((c*m,c*p,c*p*.64,splay*a)
                 for m,p,a in ((69.,91.,1.),(74.,96.,0.),(78.,99.,.65),(82.,101.,1.)))


class HandFrame:
    def __init__(self, side, body, bind):
        self.side = side
        self.body = body
        self.bind = bind
        self.wrist = key(side,"hand")
        self.base = bind[self.wrist]
        self.digits = {d:tuple(key(side,f"{d}_{part}") for part in PARTS) for d in DIGITS}
        self.digits["thumb"] = tuple(key(side,t) for t in THUMB)
        self.parents = tuple(k for chain in self.digits.values() for k in chain)
        self.carriers = tuple(key(side,c) for c in CARRIERS)
        for chain in self.digits.values():
            if tuple(body.segments[k].parent for k in chain)!=(self.wrist,*chain[:2]):
                raise ValueError("The pinned hand hierarchy changed")
        # Anatomical axes expressed in the bind wrist frame.
        axes = inverse(self.base.orientation_xyzw)
        wrist = self.base.position_m
        idx,mid,lit = (bind[self.digits[d][0]].position_m for d in ("index","middle","little"))
        self.axis = unit(rotate(axes,sub(mid,wrist)))
        self.radial = in_plane(rotate(axes,sub(idx,lit)),self.axis)
        n = unit(cross(self.axis,self.radial))
        self.palmar = n if dot(n,rotate(axes,(0.,0.,-1.)))>0 else tuple(-v for v in n)
        self.palm_length = dot(rotate(axes,sub(mid,wrist)),self.axis)
        self.wrist_axes = (unit(cross(self.axis,self.palmar)),unit(cross(self.axis,self.radial)))
        self.axes = {}
        self.rest = {k:body.segments[k].rest for k in self.parents}
        for digit,chain in self.digits.items():
            for joint in chain:
                q = inverse(bind[joint].orientation_xyzw)
                pal = rotate(q,rotate(self.base.orientation_xyzw,self.palmar))
                radial = rotate(q,rotate(self.base.orientation_xyzw,self.radial))
                lateral = tuple(-v for v in radial) if digit in ("ring","little") else radial
                flex = unit(cross(Y,pal))
                spread = unit(cross(Y,lateral))
                self.axes[joint] = (flex,spread)
        self.thumb_roll_sign = 1. if dot(cross(self.axis,self.radial),self.palmar)>0 else -1.

    def encode(self, goal):
        finger = goal.fingers
        spreads = tuple(x[3] for x in finger)
        groups = [scaled(x[:3],FINGER_LIMITS[:3]) for x in finger]
        groups.extend((scaled(spreads[:3],(FINGER_LIMITS[3],)*3),
                       scaled((spreads[3],*goal.palm),(FINGER_LIMITS[3],*PALM_LIMITS)),
                       (*scaled(goal.wrist,WRIST_LIMITS),0.),
                       scaled(goal.thumb[:3],THUMB_LIMITS[:3]),
                       (*scaled(goal.thumb[3:],THUMB_LIMITS[3:]),0.)))
        return {k:rotation(v) for k,v in zip(self.carriers,groups)}

    def decode(self, rotations):
        data = [rotation_vector(rotations.get(k,IDENTITY_Q)) for k in self.carriers]
        if abs(data[6][2])>TOL or abs(data[8][2])>TOL:
            raise ValueError("Unused hand chart channels must be zero")
        x = (*data[4],data[5][0])
        fingers = tuple(unscaled((*g,s),FINGER_LIMITS) for g,s in zip(data[:4],x))
        return HandGoal(unscaled(data[6][:2],WRIST_LIMITS),
                         unscaled(data[5][1:],PALM_LIMITS),fingers,
                         (*unscaled(data[7],THUMB_LIMITS[:3]),*unscaled(data[8][:2],THUMB_LIMITS[3:])))

    def wrist_delta(self, goal):
        flex, dev = goal.wrist
        return multiply(about(self.wrist_axes[1],dev),about(self.wrist_axes[0],flex))

    def palm_bend(self, point, palm, *, side_gain=None):
        transverse,longitudinal = palm
        reach = min(1.,max(0., dot(point,self.axis)/self.palm_length))
        across = dot(point,self.radial)
        # The fourth and fifth rays are the most mobile. The curvature field
        # decays to the wrist and shifts the MCP bases rather than curling fingers.
        ulnar = min(1.,max(0.,-across/.032))
        radial = min(1.,max(0.,across/.024))
        gain = side_gain if side_gain is not None else (.84*ulnar+.29*radial)
        lateral = transverse*gain*reach
        radial_sign = 1. if across>=0 else -1.
        toward = tuple(radial_sign*v for v in self.radial)
        cross_axis = unit(cross(toward,self.palmar))
        long_axis = self.wrist_axes[0]
        a = about(long_axis,longitudinal*reach)
        b = about(cross_axis,lateral)
        hinge = tuple(v*self.palm_length*.23 for v in self.axis)
        center = tuple(v*dot(point,self.axis) for v in self.axis)
        curved = add(center,rotate(b,sub(point,center)))
        return add(hinge,rotate(a,sub(curved,hinge))),multiply(a,b)

    def local(self, digit, goal):
        chain = self.digits[digit]
        delta = []
        if digit=="thumb":
            cf,ca,op,mcp,ip = goal.thumb
            flex,spread = self.axes[chain[0]]
            # CMC includes palmar abduction, adduction toward the opposing rays,
            # and axial roll, with independent MCP and IP flexion.
            delta.append(multiply(about(flex,ca+.17*op),
                         multiply(about(spread,-cf-.56*op),about(Y,self.thumb_roll_sign*op))))
            delta.extend(about(self.axes[k][0],v) for k,v in zip(chain[1:],(mcp,ip)))
        else:
            values = fphysical(goal.fingers[DIGITS.index(digit)])
            for k,angle in zip(chain,values[:3]):
                flex, spread = self.axes[k]
                q = about(flex,angle)
                if k==chain[0]:
                    q = multiply(about(spread,values[3]),q)
                delta.append(q)
        transforms = []
        for k,q in zip(chain,delta):
            rest = self.rest[k]
            pos = rest.position_m
            orient = multiply(rest.orientation_xyzw,q)
            if k==chain[0] and digit!="thumb" and goal.palm!=(0.,0.):
                pos,carpal = self.palm_bend(pos,goal.palm)
                orient = multiply(carpal,orient)
            transforms.append(Transform(pos,orient))
        return tuple(transforms)

    def chain(self,digit,goal):
        poses = []
        for local in self.local(digit,goal):
            poses.append(local if not poses else poses[-1].compose(local))
        return tuple(poses)

    def tip(self,digit,goal):
        # A probe on the distal phalanx at its measured bone-tail distance.
        k = self.digits[digit][-1]
        return self.chain(digit,goal)[-1].point((0.,self.body.segments[k].length_m,0.))


@dataclass(frozen=True)
class HandMove:
    left: HandGoal | None = None
    right: HandGoal | None = None
    arm: ArmMove | None = None
    speed: float = .38
    schema: str = SCHEMA

    def compile(self,motor):
        anatomy = motor.kinematics.anatomy
        if self.schema!=SCHEMA or not isinstance(anatomy,HandAnatomy) or motor.active:
            raise ValueError("Select a supported Hand Lab move while the motor is at rest")
        targets = []
        for side in SIDES:
            value = getattr(self,side)
            if value is None:
                continue
            if not isinstance(value,HandGoal):
                raise ValueError("Expected a typed hand objective")
            targets.extend(Target(JointGoal(k,q)) for k,q in anatomy.hands[side].encode(value).items())
        if self.arm is not None:
            if not isinstance(self.arm,ArmMove):
                raise ValueError("Expected a typed supporting arm request")
            targets.extend(self.arm.compile(motor).objectives)
        return HandSamples(uuid4().hex,tuple(targets),finite_between(self.speed,.15,.50))


class HandSamples(Move):
    """Permit a bounded batch of already validated direct chart objectives."""
    def __post_init__(self):
        name(self.command_id)
        if (self.schema!="mk37.ues.move/1" or type(self.objectives) is not tuple or
                not 1<=len(self.objectives)<=MAX_JOINT_GOALS or self.constraints or self.preferred or
                any(not isinstance(t,Target) or not isinstance(t.goal,JointGoal) for t in self.objectives)):
            raise ValueError("Expected 1–24 direct anatomical samples")
        finite_between(self.speed,.15,.50)


class HandKinematics(Kinematics):
    def configure(self,targets):
        if not targets or len(targets)>MAX_JOINT_GOALS:
            raise ValueError("Invalid anatomical sample count")
        keys = [t.goal.joint for t in targets if isinstance(t,Target) and isinstance(t.goal,JointGoal)]
        if len(keys)!=len(targets) or len(keys)!=len(set(keys)) or not set(keys)<=self.indices.keys():
            raise ValueError("Incompatible hand sample goals")
        return np.array(sorted(self.indices[k] for k in keys),dtype=int),()


class HandMotor(ContinuousMotor):
    """Use the unchanged scheduler and sole publisher with direct chart batches."""
    def __init__(self, anatomy):
        super().__init__(anatomy)
        self.kinematics = HandKinematics(anatomy)

    def submit(self, owner, move):
        if not isinstance(move,HandSamples):
            raise ValueError("Use a HandMove or ArmMove compiled by the Hand Lab")
        return super().submit(owner,move)

    def cancel(self, owner):
        # Chart interpolation is certified for its rest-to-rest segment. Do not
        # replace that with a carrier-only braking curve past an anatomical limit.
        with self._lock:
            self._check_owner(owner)
            active=self._active
            if active is None:
                return self.feedback
            if active.paused:
                return super().cancel(owner)
            active.stopping="cancelling"
            return self._emit(active.request.command_id,"cancelling",self.feedback.progress)


class HandAnatomy(ArmAnatomy):
    def __init__(self, body):
        super().__init__(body)
        self.arms_only = ArmAnatomy(body)
        self.hands = {s:HandFrame(s,body,self.bind) for s in SIDES}
        self.hand_carriers = frozenset(k for hand in self.hands.values() for k in hand.carriers)
        self.preview |= self.hand_carriers
        if len(self.preview)!=MAX_JOINT_GOALS:
            raise ValueError("The hand profile must fit the existing publisher")
        self.visual |= frozenset(k for hand in self.hands.values() for k in (hand.wrist,*hand.parents))

    def hand_goals(self, state):
        qs = {k:state.joints[k].orientation_xyzw for k in self.hand_carriers}
        return {side:h.decode(qs) for side,h in self.hands.items()}

    def fk(self, rotations=None):
        rotations = rotations or {}
        if not rotations.keys()<=self.preview:
            raise ValueError("Unknown anatomical chart coordinate")
        arm = self.arms_only.fk({k:q for k,q in rotations.items() if k in self.arms_only.preview})
        physical = dict(arm)
        for hand in self.hands.values():
            if not any(rotations.get(k,IDENTITY_Q)!=IDENTITY_Q for k in hand.carriers):
                continue
            state = hand.decode(rotations)
            base = arm[hand.wrist]
            wrist = Transform(base.position_m,multiply(base.orientation_xyzw,hand.wrist_delta(state)))
            physical[hand.wrist] = wrist
            for digit,chain in hand.digits.items():
                for k,local in zip(chain,hand.local(digit,state)):
                    physical[k]=physical[self.segments[k].parent].compose(local)
        return MappingProxyType(physical)

    def hand_feedback(self,state):
        goals = self.hand_goals(state)
        return {"schema":"mk37.ues2.hand_feedback/1","pose_revision":state.revision,
                "sides":{side:{"goal_deg":goals[side].wire(),
                  "effective_finger_deg":dict(zip(DIGITS,map(fphysical,goals[side].fingers))),
                  "wrist_pose_xyzw":state.pose.transforms[h.wrist].orientation_xyzw,
                  "fingertips_rig_m":{d:state.pose.transforms[chain[-1]].point(
                      (0.,self.body.segments[chain[-1]].length_m,0.)) for d,chain in h.digits.items()}}
                         for side,h in self.hands.items()}}


def engine(body):
    return HandMotor(HandAnatomy(body))
