"""Phase-specific calibrated targets and guided test levels."""
from dataclasses import asdict

import numpy as np

from BlackPrince.eye25.profile import EyeGoal,OcularMove
from BlackPrince.face26.profile import FaceMove,FaceSide,LABELS,SIDES
from BlackPrince.head24.profile import CervicalMove

# Millimetre targets are individual local shape targets on the pinned model.
# The source donor and local operating region determine each target.
MAXIMA_MM={
    "inner_raise":4.60,"outer_raise":4.45,"brow_lower":4.30,"brow_draw":4.05,
    "cheek_raise":4.25,"orbital_tighten":2.55,"cheek_compress":3.40,
    "cheek_lateral":3.55,"nose_wrinkle":2.42,
}
LEVELS=(.30,.62,1.)
CASES=(
    ("brow_raise","Inner and outer brow raise","Separate medial and lateral lift"),
    ("brow_lower","Brow lowering and inward draw","Downward and inward movement"),
    ("orbital","Cheek lift and periocular tightening","Check eyelash and lower rim"),
    ("midface","Cheek compression, side pull and nasal bridge","Compare both cheek directions and the bridge"),
    ("ocular","Facial, eye and lid coordination","Strongest combined face pose with gaze and lid motion"),
    ("head","Facial and head coordination","Strong asymmetric face pose during cervical motion"),
)


def calibrate_delta(delta,target_mm):
    """Calibrate a single measured field while retaining its localized support."""
    if not np.isfinite(delta).all() or not np.isfinite(target_mm) or target_mm<=0.:
        raise ValueError("Expected a finite, positive isolated field target")
    peak=float(np.linalg.norm(delta,axis=1).max(initial=0.))
    if peak<1e-8:
        raise ValueError("No measurable facial field to calibrate")
    return delta*(target_mm*.001/peak)


def scaled(side,amount):
    return FaceSide(**{k:v*amount for k,v in asdict(side).items()})


def guide(case,speed,intensity,side="both",channel=None):
    """Test three levels of each designated functional control and hold the final one."""
    zero=FaceSide()
    if channel is not None:
        if channel not in LABELS:
            raise ValueError("Unknown facial channel")
        action=FaceSide(**{channel:1.})
        stops=((action,action),)
    elif case=="brow_raise":
        stops=tuple((g,g) for g in (FaceSide(inner_raise=1.),FaceSide(outer_raise=1.)))
    elif case=="brow_lower":
        stops=tuple((g,g) for g in (FaceSide(brow_lower=1.),FaceSide(brow_draw=1.)))
    elif case=="orbital":
        stops=tuple((g,g) for g in (FaceSide(cheek_raise=1.),FaceSide(orbital_tighten=1.)))
    elif case=="midface":
        stops=tuple((g,g) for g in (FaceSide(cheek_compress=1.),FaceSide(cheek_lateral=1.),
                                    FaceSide(nose_wrinkle=1.)))
    elif case=="ocular":
        stops=((FaceSide(cheek_raise=.92,orbital_tighten=.7,inner_raise=.85),
                FaceSide(outer_raise=.88,cheek_compress=.82)),)
    elif case=="head":
        stops=((FaceSide(inner_raise=1.,cheek_raise=.90),FaceSide(outer_raise=.85,brow_draw=.8)),)
    else:
        raise ValueError("Unknown facial review")
    if side not in ("both",*SIDES) or not 0.<intensity<=1.:
        raise ValueError("Choose a supported review side and intensity")
    ocular=case=="ocular" and channel is None
    head=case=="head" and channel is None
    sequence=[]
    for pair in stops:
        for i,f in enumerate(LEVELS):
            amount=f*intensity
            goals=tuple(scaled(g,amount) if side in ("both",s) else zero for s,g in zip(SIDES,pair))
            eyes=(OcularMove(EyeGoal(5.*f,-2.*f,.68*f),EyeGoal(5.*f,-2.*f,.28*f))
                  if ocular else None)
            neck=(CervicalMove((4.*f,-5.*f,2.*f),(5.*f,13.*f,3.*f))
                  if head else None)
            sequence.append((FaceMove(*goals,speed=speed),eyes,neck,i==len(LEVELS)-1))
    return sequence
