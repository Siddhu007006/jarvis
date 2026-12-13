"""Load and validate the canonical body against its declared rigid coordinate frame."""
from dataclasses import dataclass
import json
from math import isfinite, sqrt
from pathlib import Path
from types import MappingProxyType

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "capabilities" / "ues_body_v1.json"
IDENTITY_Q = (0., 0., 0., 1.)
TOL = 2e-5


def vector(value, size):
    if (type(value) not in (tuple, list) or len(value) != size or
            any(type(x) not in (int, float) or not isfinite(x) for x in value)):
        raise ValueError(f"Expected {size} finite numerical components")
    return tuple(float(x) for x in value)


def dot(a, b):
    return sum(x*y for x, y in zip(a,b))


def norm(a):
    return sqrt(dot(a,a))


def quaternion(value):
    q = vector(value, 4)
    length = norm(q)
    if abs(length-1.) > TOL:
        raise ValueError("Quaternion must be unit length in xyzw order")
    return tuple(x/length for x in q)


def multiply(a,b):
    x,y,z,w = a
    i,j,k,l = b
    return (w*i+x*l+y*k-z*j,w*j-x*k+y*l+z*i,w*k+x*j-y*i+z*l,w*l-x*i-y*j-z*k)


def inverse(q):
    return (-q[0],-q[1],-q[2],q[3])


def rotate(q,v):
    return multiply(multiply(q,(*v,0.)),inverse(q))[:3]


def add(a,b):
    return tuple(x+y for x,y in zip(a,b))


def sub(a,b):
    return tuple(x-y for x,y in zip(a,b))


def cross(a,b):
    x,y,z=a
    i,j,k=b
    return (y*k-z*j,z*i-x*k,x*j-y*i)


@dataclass(frozen=True)
class Transform:
    position_m: tuple
    orientation_xyzw: tuple

    def __post_init__(self):
        object.__setattr__(self,"position_m",vector(self.position_m,3))
        object.__setattr__(self,"orientation_xyzw",quaternion(self.orientation_xyzw))

    def compose(self, child):
        return Transform(add(self.position_m,rotate(self.orientation_xyzw,child.position_m)),
                         multiply(self.orientation_xyzw,child.orientation_xyzw))

    def point(self, position):
        return add(self.position_m,rotate(self.orientation_xyzw,position))


@dataclass(frozen=True)
class Segment:
    id: str
    bone: str
    parent: str | None
    region: str
    rest: Transform
    length_m: float
    preview_supported: bool


class Anatomy:
    """Topologically ordered body definition. Visual-only bones still follow FK."""
    def __init__(self, manifest):
        if manifest["schema"]!="mk37.ues.anatomy/1" or manifest["coordinates"]!={
                "space":"rig_m","handedness":"right","up":"+Z","forward":"-Y",
                "distance":"m","angles":"rad","quaternion":"xyzw","local_delta":"rest_then_delta"}:
            raise ValueError("Unknown anatomical schema or coordinate convention")
        parsed = {}
        records = {}
        names = set()
        for row in manifest["segments"]:
            name,parent,bone = row["id"],row["parent"],row["blender_bone"]
            if (not name or not bone or name in parsed or bone in names or
                    parent is not None and parent not in parsed or row["region"] not in manifest["regions"]):
                raise ValueError(f"Duplicate, unordered or invalid segment {name}")
            length, = vector([row["length_m"]],1)
            if length<=0:
                raise ValueError(f"Nonpositive length for {name}")
            rest = row["parent_rest"]
            parsed[name] = Segment(name,bone,parent,row["region"],
                                   Transform(rest["position_m"],rest["orientation_xyzw"]),length,
                                   row["preview_actuation"]=="orientation")
            records[name] = {k:row[k] for k in ("kind","anatomical_limits_rad","qualification")}
            names.add(bone)
        if sum(item.parent is None for item in parsed.values())!=1:
            raise ValueError("Expected exactly one root")
        for mapping in manifest["humanoid"].values():
            if len(set(mapping.values()))!=len(mapping) or not set(mapping.values())<=set(parsed):
                raise ValueError("Humanoid map must target unique known segments")
        for landmark in manifest["landmarks"]:
            if landmark["segment"] not in parsed:
                raise ValueError("Landmark refers to an unknown segment")
            vector(landmark["local_offset_m"],3)
        self.segments = MappingProxyType(parsed)
        self.records = MappingProxyType({key:MappingProxyType(value) for key,value in records.items()})
        self.source_sha256 = manifest["source"]["master_sha256"]
        self.preview = frozenset(key for key,segment in parsed.items() if segment.preview_supported)

    def fk(self, rotations=None):
        rotations = rotations or {}
        if not rotations.keys() <= self.preview:
            raise ValueError("FK delta includes an unsupported or unknown joint")
        poses = {}
        for name,segment in self.segments.items():
            rest = segment.rest
            local = (Transform(rest.position_m,multiply(rest.orientation_xyzw,quaternion(rotations[name])))
                     if name in rotations else rest)
            poses[name] = local if segment.parent is None else poses[segment.parent].compose(local)
        return MappingProxyType(poses)

    def ancestors(self, joint):
        parent = self.segments[joint].parent
        while parent is not None:
            yield parent
            parent = self.segments[parent].parent


def load_anatomy(path=INVENTORY):
    return Anatomy(json.loads(Path(path).read_text(encoding="utf-8")))

