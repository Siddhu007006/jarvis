"""Build diagnostic, traceable lifts and closures through the shared motor."""
from dataclasses import replace

from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.face26.profile import FaceMove,FaceSide,LABELS,SIDES
from BlackPrince.face26r1.ranges import guide as r1_guide,scaled

LEVELS=(.25,.50,.75,1.)
CASES=(
    ("brow_raise","Inner and outer brow raise","Watch the complete eyebrow strips"),
    ("brow_lower","Brow lowering","Watch the inner and outer brow descend"),
    ("brow_draw","Inward brow draw","Inspect the space between the brow heads"),
    ("cheek_raise","Cheek lifting","Look at the broad cheek below the lower rim"),
    ("cheek_compress","Cheek compression","Check the front and side silhouettes"),
    ("orbital_tighten","Periocular tightening","Inspect the rim with eyelids at neutral"),
    ("lids","Independent eyelid closure","Watch each side at an equal closure"),
    ("ocular","Facial, eye and eyelid coordination","Original held R1 target and the repaired surface"),
    ("head","Face and head coordination","Sweep head targets with a held facial contour"),
)


def plan(case,speed,intensity,side,channel=None):
    if side not in ("both",*SIDES) or not 0.<intensity<=1.:
        raise ValueError("Choose a side and a positive peak intensity")
    if channel:
        if channel not in LABELS:
            raise ValueError("Unknown facial control")
        case=channel
    zero=FaceSide()
    eyes=head=None
    if case in ("ocular","head"):
        old,eyes,head,_=r1_guide(case,speed,1.)[-1]
        pairs=((old.left,old.right),)
    elif case=="lids":
        pairs=((zero,zero),)
    else:
        fields=("inner_raise","outer_raise") if case=="brow_raise" else (case,)
        pairs=tuple((FaceSide(**{f:1.}),)*2 for f in fields)
    out=[]
    for pair in pairs:
        for level in LEVELS:
            amount=intensity*level
            goals=tuple(scaled(g,amount) if side in ("both",s) else zero for s,g in zip(SIDES,pair))
            if case=="lids":
                eye=OcularMove(*(EyeGoal(closure=amount if side in ("both",s) else 0.) for s in SIDES))
            elif eyes:
                eye=OcularMove(*(EyeGoal(g.turn_deg*amount,g.lift_deg*amount,g.closure*amount)
                                 if side in ("both",s) else EyeGoal() for s,g in zip(SIDES,(eyes.left,eyes.right))))
            else:
                eye=None
            cervical=None if head is None else replace(head,
                       neck_deg=tuple(v*amount for v in head.neck_deg),
                       head_deg=tuple(v*amount for v in head.head_deg))
            out.append((FaceMove(*goals,speed=speed),eye,cervical,level==1.))
    return out
