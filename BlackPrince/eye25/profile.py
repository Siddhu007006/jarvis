"""Bounded ocular objectives in the existing cervical motor and pose publisher."""
from dataclasses import asdict, dataclass
from math import acos, atan2, cos, degrees, hypot, radians, sin
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from BlackPrince.hand23.profile import HandSamples, MAX_JOINT_GOALS
from BlackPrince.head24.profile import LIMITS, CervicalAnatomy, CervicalMotor
from BlackPrince.ues.anatomy import IDENTITY_Q, Transform, inverse, multiply, rotate, sub, vector
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues1.kinematics import Target, rotation, rotation_vector
from BlackPrince.ues1.motion import ContinuousMotor

EYES = ("joint.left_eye","joint.right_eye")
POINT, FIXATION = "helper.eye_l", "helper.eye_r"
CHART = frozenset((*EYES,POINT,FIXATION))
SIDE = ("left","right")
ANGLES = (12.,9.)
SCALE = .039
FORWARD = (0.,-1.,0.)
SCHEMA = "mk37.ues2.ocular_goal/1"


@dataclass(frozen=True)
class EyeGoal:
    turn_deg: float = 0.
    lift_deg: float = 0.
    closure: float = 0.

    def __post_init__(self):
        finite_between(self.turn_deg,-ANGLES[0]-1e-7,ANGLES[0]+1e-7)
        finite_between(self.lift_deg,-ANGLES[1]-1e-7,ANGLES[1]+1e-7)
        finite_between(self.closure,-1e-8,1.+1e-8)
        if not feasible(self.turn_deg,self.lift_deg):
            raise ValueError("Combined eye rotation exceeds the diagnostic envelope")

    def encode(self):
        return rotation((SCALE*self.turn_deg/ANGLES[0],SCALE*self.lift_deg/ANGLES[1],
                         SCALE*self.closure))


def feasible(turn,lift):
    return (turn/ANGLES[0])**2+(lift/ANGLES[1])**2<=1.+1e-8


def read_eye(carrier):
    x,y,c = rotation_vector(carrier)
    return EyeGoal(float(x/SCALE*ANGLES[0]),float(y/SCALE*ANGLES[1]),
                   float(np.clip(c/SCALE,0.,1.)))


def target(key,value):
    return Target(JointGoal(key,value))


@dataclass(frozen=True)
class OcularMove:
    left: EyeGoal | None = None
    right: EyeGoal | None = None
    point_m: tuple | None = None
    fixation: bool | None = None
    speed: float = .46

    def __post_init__(self):
        finite_between(self.speed,.15,.50)
        if any(e is not None and not isinstance(e,EyeGoal) for e in (self.left,self.right)):
            raise ValueError("Expected typed eye goals")
        if self.fixation is not None and type(self.fixation) is not bool:
            raise ValueError("Fixation must be explicitly enabled or disabled")
        if self.point_m is not None:
            object.__setattr__(self,"point_m",vector(self.point_m,3))
            if self.fixation is not True:
                raise ValueError("A spatial point requires fixation enabled")

    def to_wire(self):
        return {"schema":SCHEMA,"space":"rig_m","angle_unit":"deg",**asdict(self)}

    def compile(self, model, extras=()):
        goals = [target(k,e.encode()) for k,e in zip(EYES,(self.left,self.right)) if e is not None]
        if self.point_m is not None:
            goals.append(target(POINT,model.encode_point(self.point_m)))
        if self.fixation is not None:
            goals.append(target(FIXATION,rotation((SCALE*float(self.fixation),0.,0.))))
        return HandSamples(uuid4().hex,tuple(goals)+tuple(extras),self.speed)


class OcularAnatomy(CervicalAnatomy):
    def __init__(self, body):
        super().__init__(body)
        self.preview |= CHART
        self.visual |= frozenset(EYES)
        self.eye_center = np.mean([self.bind[k].position_m for k in EYES],axis=0)
        self.eye_axes = {k:tuple(rotate(inverse(self.bind[k].orientation_xyzw),a)
                                for a in ((1.,0.,0.),FORWARD,(0.,0.,1.))) for k in EYES}

    def point(self, yaw_deg, pitch_deg, distance_m):
        y,p = map(radians,(yaw_deg,pitch_deg))
        ray = (sin(y)*cos(p),-cos(y)*cos(p),sin(p))
        return tuple(map(float,self.eye_center+distance_m*np.array(ray)))

    def encode_point(self, point):
        x,y,z = np.asarray(vector(point,3))-self.eye_center
        if not .19<=-y<=2.6 or abs(x)>1.4 or abs(z)>.85:
            raise ValueError("Fixation point is outside the forward laboratory workspace")
        return rotation((float(x/1.4*SCALE),float((-y-.75)/1.9*SCALE),float(z/.85*SCALE)))

    def decode_point(self, rotations):
        x,y,z = rotation_vector(rotations.get(POINT,IDENTITY_Q))
        return self.eye_center+np.array((1.4*x/SCALE,-.75-1.9*y/SCALE,.85*z/SCALE))

    def preceding(self, rotations):
        return super().fk({k:q for k,q in rotations.items() if k in self.preview and k not in CHART})

    def angles(self, key, pose, point):
        frame = pose[key]
        local = np.asarray(rotate(inverse(frame.orientation_xyzw),tuple(point-frame.position_m)))
        x,y,z = (float(local@axis) for axis in self.eye_axes[key])
        return (degrees(atan2(x,y)),degrees(atan2(z,hypot(x,y)))),y

    def evaluate(self, rotations, before, *, clamp=True):
        strength = float(np.clip(rotation_vector(rotations.get(FIXATION,IDENTITY_Q))[0]/SCALE,0.,1.))
        point = self.decode_point(rotations) if strength else None
        result = {}
        for k in EYES:
            e = read_eye(rotations.get(k,IDENTITY_Q))
            yaw,pitch = e.turn_deg,e.lift_deg
            if point is not None:
                (ty,tp), forward = self.angles(k,before,point)
                yaw,pitch = yaw*(1.-strength)+ty*strength,pitch*(1.-strength)+tp*strength
                if not clamp and (forward<=.07 or not feasible(yaw,pitch)):
                    raise ValueError("Target cannot be held within both eye envelopes")
                scale = max(1.,hypot(yaw/ANGLES[0],pitch/ANGLES[1]))
                yaw,pitch = yaw/scale,pitch/scale
            # Follow downward gaze using a small portion of the authored lid travel.
            # This fades to zero at full closure and when looking straight ahead.
            follow = .13*max(0.,-pitch/ANGLES[1])
            closed = e.closure+(1.-e.closure)*follow
            result[k] = (yaw,pitch,float(np.clip(closed,0.,1.)))
        return result,point

    def fk(self, rotations=None):
        rotations = rotations or {}
        before = self.preceding(rotations)
        if not any(rotations.get(k,IDENTITY_Q)!=IDENTITY_Q for k in CHART):
            return before
        channels,_ = self.evaluate(rotations,before)
        out = dict(before)
        for k,(yaw,pitch,_) in channels.items():
            if yaw==pitch==0.:
                continue
            x,front,up = self.eye_axes[k]
            y,p = map(radians,(yaw,pitch))
            # Unique shortest rotation from bind forward to the gaze direction.
            v = np.asarray(x)*sin(y)*cos(p)+np.asarray(front)*cos(y)*cos(p)+np.asarray(up)*sin(p)
            axis = np.cross(front,v)
            size = np.linalg.norm(axis)
            if size<1e-12:
                continue
            q = rotation(axis/size*atan2(size,float(v@front)))
            frame = before[k]
            out[k] = Transform(frame.position_m,multiply(frame.orientation_xyzw,q))
        return MappingProxyType(out)

    def feedback(self, state):
        channels,point = self.channels(state)
        return {"schema":"mk37.ues2.ocular_feedback/1","revision":state.revision,
                "point_m":None if point is None else point.tolist(),
                "sides":{s:{"angles_deg":list(channels[k][:2]),"closure":channels[k][2],
                         "fixation_error_deg":None if point is None else self.error_deg(state,k,point)}
                         for s,k in zip(SIDE,EYES)}}

    def channels(self,state):
        rotations = {k:state.joints[k].orientation_xyzw for k in CHART}
        poses = state.pose.transforms
        frames = {k:poses[self.segments[k].parent].compose(self.segments[k].rest) for k in EYES}
        return self.evaluate(rotations,frames)

    def error_deg(self,state,key,point):
        eye = state.pose.transforms[key]
        ray = np.asarray(rotate(eye.orientation_xyzw,self.eye_axes[key][1]))
        v = np.asarray(point)-eye.position_m
        return degrees(acos(float(np.clip(ray@v/np.linalg.norm(v),-1.,1.))))


class OcularMotor(CervicalMotor):
    def _plan(self, owner, move, *, commit):
        with self._lock:
            self._check_owner(owner)
            if not isinstance(move,HandSamples):
                raise ValueError("Use a compiled anatomical move")
            now = self.kinematics.rotations(self._pose)
            used = {k for k,q in now.items() if q!=IDENTITY_Q}
            if self._active:
                used |= {t.goal.joint for t in self._active.targets}
                if (move is not self._active.request and
                        any(t.goal.joint not in CHART|LIMITS.keys() for t in self._active.targets)):
                    raise ValueError("Wait for the active limb movement to settle")
            end = dict(now)
            end.update((t.goal.joint,t.goal.orientation_xyzw) for t in move.objectives)
            used |= {k for k,q in end.items() if q!=IDENTITY_Q}
            if len(used)>MAX_JOINT_GOALS:
                raise ValueError("The combined command exceeds the active joint capacity")
            model = self.kinematics.anatomy
            model.evaluate(end,model.preceding(end),clamp=False)
            return ContinuousMotor._plan(self,owner,move,commit=commit)

    def _curve(self, begin, velocity, acceleration, end, speed):
        curve = super()._curve(begin,velocity,acceleration,end,speed)
        if curve is None:
            return None
        for key in EYES:
            x,y,c = curve.p[:,self.kinematics.indices[key]].T/SCALE
            if (np.max(x*x+y*y)>1.+1e-8 or min(c)<-1e-8 or max(c)>1.+1e-8):
                return None
        index = self.kinematics.indices[FIXATION]
        flags = curve.p[:,index]/SCALE
        if (np.max(np.abs(flags[:,1:]))>1e-8 or min(flags[:,0])<-1e-8 or max(flags[:,0])>1.+1e-8):
            return None
        if max(flags[:,0])<=1e-8:
            return curve
        model = self.kinematics.anatomy
        try:
            for t in np.linspace(0.,curve.seconds,13):
                q = self.kinematics.rotations(curve.sample(float(t))[0])
                model.evaluate(q,model.preceding(q),clamp=False)
        except ValueError:
            return None
        return curve


def engine(body):
    return OcularMotor(OcularAnatomy(body))
