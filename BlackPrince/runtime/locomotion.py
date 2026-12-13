"""Reference-floor foot placement for the existing UES pose authority."""

from dataclasses import dataclass
import re
from uuid import uuid4

from BlackPrince.hand23.profile import HandSamples
from BlackPrince.runtime.stance import CONTACT_SCALE, FOOT_OFFSETS, HIPS, SIDES, TRAVEL, StanceGoal, contact_channels
from BlackPrince.ues.anatomy import add
from BlackPrince.ues.motor import JointGoal, finite_between
from BlackPrince.ues1.kinematics import Target, rotation


@dataclass(frozen=True)
class StepGoal:
    """Move the standing footprint in rig space, with one swing at a time."""

    lateral_m: float
    forward_m: float
    leading: str

    def __post_init__(self):
        finite_between(self.lateral_m, -.025, .025)
        finite_between(self.forward_m, -.065, .065)
        if self.leading not in SIDES or abs(self.lateral_m) + abs(self.forward_m) < .008:
            raise ValueError("Foot placement needs a side and at least 8 mm of travel.")

    @classmethod
    def from_request(cls, request):
        match = re.fullmatch(r"step-(forward|backward|left|right) ([1-6])", request)
        if not match or (match[1] in ("left", "right") and int(match[2]) > 2):
            raise ValueError("The foot placement preview takes 1–6 cm forward or backward, or 1–2 cm sideways.")
        direction, amount = match[1], int(match[2]) / 100.
        return cls({"left": amount, "right": -amount}.get(direction, 0.),
                   {"forward": amount, "backward": -amount}.get(direction, 0.),
                   "right" if direction in ("right", "backward") else "left")


@dataclass(frozen=True)
class StepPhase:
    label: str
    stance: StanceGoal
    travel: tuple
    left: tuple
    right: tuple

    def values(self):
        return {TRAVEL: self.travel, FOOT_OFFSETS["left"]: self.left, FOOT_OFFSETS["right"]: self.right}

    def compile(self):
        contacts = tuple(Target(JointGoal(key, rotation(tuple(CONTACT_SCALE * component for component in value))))
                         for key, value in self.values().items())
        return HandSamples(uuid4().hex, self.stance.objectives() + contacts, .45)

    def settle(self):
        midpoint = tuple((a + b) / 2. for a, b in zip(self.left, self.right, strict=True))
        return StepPhase("settle", StanceGoal(lowering_m=.010), midpoint, self.left, self.right)


def plan_steps(anatomy, joints, goal):
    """Build geometric waypoints. Each interval uses the continuous UES planner."""
    before = {key: state.orientation_xyzw for key, state in joints.items()}
    current = contact_channels(before)
    feet = {side: current[FOOT_OFFSETS[side]] for side in SIDES}
    if max(abs(value[2]) for value in feet.values()) > 1.e-8:
        raise ValueError("Wait for both feet to return to the reference ground.")
    previous_stance = anatomy._decode(before)
    phases = [StepPhase("current", previous_stance, current[TRAVEL], feet["left"], feet["right"])]
    delta = (goal.lateral_m, -goal.forward_m, 0.)
    hips = anatomy.bind[HIPS].position_m
    lower = StanceGoal(lowering_m=.012)
    trailing = "right" if goal.leading == "left" else "left"

    def append(label, travel):
        phases.append(StepPhase(label, lower, travel, feet["left"], feet["right"]))

    for swing, support in ((goal.leading, trailing), (trailing, goal.leading)):
        anchor = add(anatomy.bind[f"joint.{support}_foot"].position_m, feet[support])
        travel = (anchor[0] - hips[0], anchor[1] - hips[1] - .048, 0.)
        append(f"transfer to {support}", travel)
        start = feet[swing]
        feet[swing] = add(start, (delta[0] / 2., delta[1] / 2., .016))
        append(f"lift {swing}", travel)
        feet[swing] = add(start, delta)
        append(f"place {swing}", travel)
    phases.append(phases[-1].settle())

    # Check the entire sequence before releasing either foot. A rest-to-rest
    # UES interval traverses this same line in carrier space with eased timing.
    for start, end in zip(phases, phases[1:]):
        controls = tuple((getattr(start.stance, key), getattr(end.stance, key))
                         for key in ("lateral_m", "forward_m", "lowering_m", "yaw_deg"))
        target_values = end.values()
        for index in range(13):
            t = index / 12.
            stance = StanceGoal(*(a + (b - a) * t for a, b in controls))
            contacts = {key: tuple(a + (b - a) * t for a, b in zip(value, target_values[key], strict=True))
                        for key, value in start.values().items()}
            anatomy._solve_stance(anatomy.bind, stance, contacts)
    return tuple(phases[1:])
