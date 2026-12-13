"""Compact review objectives. The motor generates all transitions."""
from dataclasses import replace

from BlackPrince.eye25.profile import EyeGoal, OcularMove
from BlackPrince.face26.profile import FaceMove, FaceSide
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.oral27.profile import OralGoal, OralMove

CASES = (
    ("opening", "Jaw opening and closure", "Watch jaw opening, then inspect the held lip seam"),
    ("jaw", "Jaw glide and lateral movement", "Inspect lower teeth and chin in profile and three-quarter views"),
    ("lips", "Independent lips", "Compare upper lip lift and lower lip drop"),
    ("shape", "Lip rounding and stretch", "Inspect forward movement from the side"),
    ("corners", "Independent mouth corners", "Compare left raise and right raise"),
    ("tongue", "Tongue inside and beyond the lips", "Use the cavity view for tongue body and tip"),
    ("speech", "Combined speech shapes", "Inspect the transitions between differently shaped openings"),
    ("face", "Oral, facial and ocular control", "Check the mouth with cheek, brow, eye turn and lid closure"),
    ("head", "Oral movement with head and neck", "Check alignment when head and neck change together"),
)

GOALS = {
    "opening": (OralGoal(opening=1.), OralGoal(opening=.25, seal=1.)),
    "jaw": (OralGoal(opening=.17, glide=1.), OralGoal(opening=.17, glide=-1.),
            OralGoal(opening=.18, lateral=-1.), OralGoal(opening=.18, lateral=1.)),
    "lips": (OralGoal(opening=.15, upper_lift=1.), OralGoal(opening=.15, lower_drop=1.)),
    "shape": (OralGoal(opening=.18, rounding=.94, lip_reach=.48),
              OralGoal(opening=.18, spread=1.), OralGoal(press=.85, lip_reach=-.35)),
    "corners": (OralGoal(left_corner=1., right_corner=-.20),
                OralGoal(right_corner=1., left_corner=-.20)),
    "tongue": (OralGoal(opening=.70, extension=-.8, tip=.6),
               OralGoal(opening=.77, extension=.90, tip=.15, body=.3, curl=.24, tongue_side=-.6)),
    "speech": (OralGoal(opening=.65, lower_drop=.25), OralGoal(opening=.25, spread=.65, upper_lift=.31),
               OralGoal(opening=.31, rounding=.8, lip_reach=.35)),
    "face": (OralGoal(opening=.40, left_corner=.6, rounding=.3),),
    "head": (OralGoal(opening=.42, right_corner=.7),),
}


def plan(case, intensity=1., speed=.40, channel=None, signed=1.):
    if channel is not None:
        return [(OralMove(OralGoal(**{channel: signed * intensity}), speed), None, None, None)]
    entries = []
    for full in GOALS[case]:
        goal = replace(full, **{name: intensity * value for name, value in vars(full).items()})
        face = eyes = head = None
        if case == "face":
            face = FaceMove(FaceSide(cheek_raise=.64, inner_raise=.6), FaceSide(cheek_compress=.43))
            eyes = OcularMove(EyeGoal(6., -1., .19), EyeGoal(6., -1., .27))
        if case == "head":
            head = CervicalMove((2., 4., -3.), (5., 11., 2.))
        entries.append((OralMove(goal, speed), face, eyes, head))
    return entries


def compiled(entry, model):
    move, face, eyes, head = entry
    extra = () if head is None else head.compile().objectives
    if eyes is not None:
        extra = eyes.compile(model, extra).objectives
    if face is not None:
        extra = face.compile(extra).objectives
    return move.compile(extra)
