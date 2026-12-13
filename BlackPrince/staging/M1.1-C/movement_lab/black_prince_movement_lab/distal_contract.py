"""Portable anatomical request adapter to the existing body Command contract."""
from math import hypot, isfinite

from .motor_contract import Command, SIDES

# Engineering bounds for this rig. Signs follow anatomical movement.
LIMITS={"elbow":(0.,138.),"twist":(-75.,75.),"wrist":(-62.,68.),"dev":(-19.,32.)}
NEUTRAL={"elbow":15.,"twist":0.,"wrist":0.,"dev":0.}
LABELS={"elbow":"Elbow flexion","twist":"Pronation (+) / supination (-)",
        "wrist":"Wrist flexion (+) / extension (-)","dev":"Ulnar (+) / radial (-)"}
TARGET_TOLERANCE_M=.012


def bounded(settings):
    if set(settings)-set(LIMITS):
        raise ValueError("Expected only elbow, forearm and wrist angles")
    result={}
    for name,(a,b) in LIMITS.items():
        val=float(settings.get(name,NEUTRAL[name]))
        if not isfinite(val):
            raise ValueError(f"{name} must be finite")
        result[name]=min(b,max(a,val))
    # A wrist can combine axes, but cannot simultaneously reach both single-axis end stops.
    scale=hypot(*(result[k]/LIMITS[k][result[k]>=0] for k in ("wrist","dev")))
    if scale>1.:
        for k in ("wrist","dev"):
            result[k]/=scale
    return result


def requests(command):
    if not isinstance(command,Command):
        raise ValueError("Use the existing body Command contract")
    if command.grips or command.pinches or command.bilateral_contact!="none":
        raise ValueError("Grip, digit and bilateral contact are outside the distal controller")
    active=set(command.joints)|set(command.wrist_targets)
    return {side:bounded(command.joints.get(side,{})) for side in SIDES if side in active}
