"""Deterministic bilateral scenarios. All angles are degrees."""
from math import cos, pi, sin

from .distal_contract import LIMITS, NEUTRAL

CASES=(
    ("elbow","Elbow flexion and extension","elbow"),
    ("repeat","Repeated elbow movement","elbow"),
    ("twist_25","Pronation and supination at 25 degrees","shaft"),
    ("twist_70","Pronation and supination at 70 degrees","shaft"),
    ("twist_110","Pronation and supination at 110 degrees","shaft"),
    ("flex","Wrist flexion and extension","wrist"),
    ("dev","Radial and ulnar deviation","wrist"),
    ("circle","Wrist circumduction","wrist"),
    ("combined","Combined forearm and wrist","wrist"),
    ("asymmetric","Asymmetric elbow, forearm and wrist","wrist"),
    ("manual","Manual pose or wrist target","wrist"),
)
SIDES=("L","R","B")


def smooth(t):
    return t*t*(3-2*t)


def sample(name,t):
    phase=min(1.,max(0.,float(t)))
    hump=1.-abs(2.*phase-1.)
    q=2.*pi*phase
    if name=="elbow":
        return {**NEUTRAL,"elbow":float(LIMITS["elbow"][1])*hump}
    if name=="repeat":
        return {**NEUTRAL,"elbow":18.+102.*(.5-.5*cos(6*pi*phase))}
    if name.startswith("twist_"):
        return {**NEUTRAL,"elbow":float(name.split("_")[1]),"twist":75.*sin(q)}
    if name=="flex":
        return {**NEUTRAL,"elbow":65.,"wrist":(68. if sin(q)>=0 else 62.)*sin(q)}
    if name=="dev":
        return {**NEUTRAL,"elbow":62.,"dev":(32. if sin(q)>=0 else 19.)*sin(q)}
    if name=="circle":
        return {**NEUTRAL,"elbow":67.,"wrist":46.*cos(q),"dev":(26. if sin(q)>=0 else 16.)*sin(q)}
    if name=="combined":
        return {"elbow":30.+72.*smooth(hump),"twist":62.*sin(q),"wrist":39.*sin(q),
                "dev":(24. if cos(q)>=0 else 16.)*cos(q)}
    if name=="asymmetric":
        return {"elbow":36.+84.*smooth(hump),"twist":65.*sin(q),"wrist":30.*cos(q),"dev":-14.*sin(q)}
    return dict(NEUTRAL)


def sweep(name,sides,t):
    if sides not in SIDES:
        raise ValueError("Unknown test side")
    result={}
    for side in ("L","R"):
        if side==sides or sides=="B":
            phase=(.60*t if name=="asymmetric" and side=="R" else t)
            result[side]=sample(name,phase)
        else:
            result[side]=dict(NEUTRAL)
    return result
