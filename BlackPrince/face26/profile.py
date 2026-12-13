"""Compose facial activation in the existing UES command and commit path."""
from dataclasses import asdict, dataclass
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from BlackPrince.eye25.profile import OcularAnatomy, OcularMotor
from BlackPrince.hand23.profile import HandSamples
from BlackPrince.head24.profile import HEAD
from BlackPrince.ues.anatomy import IDENTITY_Q, Segment, Transform
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues1.kinematics import Target, rotation, rotation_vector

FIELDS = {
    "brow":("inner_raise","outer_raise","brow_lower"),
    "orbital":("brow_draw","cheek_raise","orbital_tighten"),
    "midface":("cheek_compress","cheek_lateral","nose_wrinkle"),
}
LABELS = dict(zip((n for row in FIELDS.values() for n in row),
                  ("Inner brow raise","Outer brow raise","Brow lower","Brow draw inward",
                   "Cheek raise","Periocular tighten","Cheek compression","Lateral cheek pull",
                   "Nasal bridge wrinkle")))
SIDES = ("left","right")
GROUPS = {f"face.{side}.{group}":channels for side in SIDES for group,channels in FIELDS.items()}
CHANNELS = frozenset(GROUPS)
SCALE = .037
SCHEMA = "mk37.ues2.facial_goal/1"


@dataclass(frozen=True)
class FaceSide:
    inner_raise: float = 0.
    outer_raise: float = 0.
    brow_lower: float = 0.
    brow_draw: float = 0.
    cheek_raise: float = 0.
    orbital_tighten: float = 0.
    cheek_compress: float = 0.
    cheek_lateral: float = 0.
    nose_wrinkle: float = 0.

    def __post_init__(self):
        for v in asdict(self).values():
            finite_between(v,0.,1.)


@dataclass(frozen=True)
class FaceMove:
    left: FaceSide | None = None
    right: FaceSide | None = None
    speed: float = .45

    def __post_init__(self):
        finite_between(self.speed,.15,.50)
        if any(s is not None and not isinstance(s,FaceSide) for s in (self.left,self.right)):
            raise ValueError("Expected per-side facial objectives")

    def to_wire(self):
        return {"schema":SCHEMA,"intensity_unit":"normalized",**asdict(self)}

    @classmethod
    def from_wire(cls,data):
        if (type(data) is not dict or set(data)!={"schema","intensity_unit","left","right","speed"}
                or data["schema"]!=SCHEMA or data["intensity_unit"]!="normalized"):
            raise ValueError("Unknown facial objective contract")
        return cls(*(None if data[s] is None else FaceSide(**data[s]) for s in SIDES),speed=data["speed"])

    def compile(self,extras=()):
        goals = []
        for k,names in GROUPS.items():
            field = getattr(self,k.split(".")[1])
            if field is not None:
                goals.append(Target(JointGoal(k,rotation([SCALE*getattr(field,n) for n in names]))))
        return HandSamples(uuid4().hex,tuple(goals)+tuple(extras),self.speed)


def resolve(values):
    """Resolve antagonists and overlapping tissue within normalized budgets."""
    a = dict(values)
    low = a["brow_lower"]
    antagonist = max(a["inner_raise"],a["outer_raise"])
    for name in ("inner_raise","outer_raise"):
        a[name] *= 1.-low
    a["brow_lower"] *= 1.-antagonist
    a["brow_draw"] *= 1.-.45*antagonist
    for names in (("cheek_raise","orbital_tighten"),("cheek_compress","cheek_lateral")):
        divisor = max(1.,sum(a[name] for name in names))
        for name in names:
            a[name] /= divisor
    return a


class FacialAnatomy:
    """Layer virtual scalar carriers over the preserved skeletal scene graph."""
    def __init__(self,body):
        self.ocular = OcularAnatomy(body)
        markers = {k:Segment(k,k,HEAD,"face",Transform((0.,0.,0.),IDENTITY_Q),.001,True) for k in GROUPS}
        self.segments = MappingProxyType({**self.ocular.segments,**markers})
        self.preview = self.ocular.preview | CHANNELS
        self.bind = self.fk()

    def __getattr__(self, name):
        return getattr(self.ocular,name)

    def ancestors(self,joint):
        parent = self.segments[joint].parent
        while parent is not None:
            yield parent
            parent=self.segments[parent].parent

    def fk(self,rotations=None):
        skeletal = self.ocular.fk({k:q for k,q in (rotations or {}).items() if k not in CHANNELS})
        return MappingProxyType({**skeletal,**{k:skeletal[HEAD] for k in GROUPS}})

    def facial_channels(self,state):
        raw={side:{} for side in SIDES}
        for k,names in GROUPS.items():
            side=k.split(".")[1]
            raw[side].update(zip(names,(float(np.clip(x/SCALE,0.,1.))
                                     for x in rotation_vector(state.joints[k].orientation_xyzw))))
        return raw,{s:resolve(a) for s,a in raw.items()}

    def facial_feedback(self,state):
        raw,effective=self.facial_channels(state)
        return {"schema":"mk37.ues2.facial_feedback/1","revision":state.revision,"requested":raw,
                "effective":effective}


class FacialMotor(OcularMotor):
    def _curve(self,begin,velocity,acceleration,end,speed):
        curve=super()._curve(begin,velocity,acceleration,end,speed)
        if curve is None:
            return None
        indices=[self.kinematics.indices[k] for k in GROUPS]
        values=curve.p[:,indices]/SCALE
        return curve if np.min(values)>=-1e-8 and np.max(values)<=1.+1e-8 else None


def engine(body):
    return FacialMotor(FacialAnatomy(body))
