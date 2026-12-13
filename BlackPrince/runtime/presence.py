"""Bounded desktop objectives and renderer-space projection of committed UES poses."""

from dataclasses import dataclass, replace
from math import exp, isfinite, sin, sqrt, tau

from BlackPrince.arm22.profile import ElbowGoal
from BlackPrince.core_body.profile import CoreGoal
from BlackPrince.eye25.profile import EyeGoal, OcularMove
from BlackPrince.face26.profile import FaceMove, FaceSide
from BlackPrince.hand23.profile import HandGoal
from BlackPrince.oral27.profile import OralMotor
from BlackPrince.runtime.locomotion import StepGoal, plan_steps
from BlackPrince.runtime.stance import HIPS, StanceGoal, StanceMotor
from BlackPrince.shoulder21.profile import ShoulderGoal, key
from BlackPrince.ues.anatomy import inverse, load_anatomy, multiply
from BlackPrince.ues.motor import JointGoal
from BlackPrince.ues1.kinematics import Target
from BlackPrince.ues1.motion import MAX_DT_S


_OWNER = "jarvis-presence"
_GLTF_BASIS = (-sqrt(.5), 0., 0., sqrt(.5))
_PRIMARY = ("joint.hips", "joint.spine", "joint.chest", "joint.neck", "joint.head", "joint.left_eye", "joint.right_eye",
            *(key(side, part) for side in ("left", "right") for part in (
                "upper_leg", "lower_leg", "foot", "shoulder", "upper_arm", "lower_arm", "hand",
            )))
# Attention goals share the same posture and articulation charts.
_ATTENTION = {
    "IDLE": (1., 0., .05, .07),
    "LISTENING": (4., 2., .24, .10),
    "PROCESSING": (-5., -7., .11, .02),
    "SPEAKING": (2., 0., .10, .26),
    "OBSERVING": (-2., 5., .18, .09),
    "EXECUTING": (-3., 4., .12, .04),
    "AWAITING_APPROVAL": (1., 0., .26, .08),
}


@dataclass(frozen=True)
class BoneProjection:
    """Convert a canonical post-bind delta into the exported node's local basis."""

    segment: str
    parent: str
    source_rest_inverse: tuple
    basis: tuple
    basis_inverse: tuple

    @classmethod
    def from_binding(cls, anatomy, segment, renderer_world_rest):
        part = anatomy.segments[segment]
        source_world = multiply(_GLTF_BASIS, anatomy.bind[segment].orientation_xyzw)
        basis = multiply(inverse(renderer_world_rest), source_world)
        return cls(segment, part.parent, inverse(part.rest.orientation_xyzw), basis, inverse(basis))

    def delta(self, pose):
        local = multiply(inverse(pose[self.parent].orientation_xyzw), pose[self.segment].orientation_xyzw)
        source_delta = multiply(self.source_rest_inverse, local)
        return multiply(multiply(self.basis, source_delta), self.basis_inverse)


def _resting_arms(anatomy, sway, attention):
    goals = []
    for side, sign in (("left", 1.), ("right", -1.)):
        shoulder = ShoulderGoal(elevation_deg=26.5 + sign * sway + abs(attention),
                                plane_deg=28. + 5. * sign, external_deg=-3. * sign * attention,
                                girdle_lift_deg=-1.5 + .5 * sign * sway)
        upper, girdle = shoulder.encode()
        elbow = anatomy.arms[side]
        wrist = key(side, "hand")
        forearm = ElbowGoal(10. + 2. * sign * sway + 2. * abs(attention), elbow.bind_pronation - 9.)
        hand = HandGoal(wrist=(4. + sign * sway, -2.))
        goals.extend((
            Target(JointGoal(key(side, "upper_arm"), upper)), Target(JointGoal(key(side, "shoulder"), girdle)),
            Target(JointGoal(elbow.lower, elbow.encode(forearm))),
            Target(JointGoal(wrist, anatomy.hands[side].encode(hand)[wrist])),
        ))
    return tuple(goals)


class DesktopPresence:
    """Submit preview objectives to one UES motor and sample supported face channels."""

    def __init__(self):
        self.motor = StanceMotor(load_anatomy())
        self.anatomy = self.motor.kinematics.anatomy
        self.hair_segments = tuple(self.motor.hair.ids)
        self.primary_segments = _PRIMARY
        self._elapsed = 0.
        self._next_goal = 0.
        self._last_state = None
        self._mouth = 0.
        self._gaze = (0., 0.)
        self.stance = None
        self.stance_status = ""
        self._stance_waiting = False
        self._stance_move = None
        self._step_goal = None
        self._steps = ()
        self._step_phase = None
        self._stop_steps = False

    @property
    def movement_pending(self):
        return bool(self._stance_waiting or self._stance_move is not None
                    or self._step_goal is not None or self._steps or self._step_phase is not None)

    def request_stance(self, request):
        if request == "stop-steps":
            if self._steps or self._step_phase is not None:
                self._stop_steps = True
                self.stance_status = "Stopping foot placement at the next planted stance."
            else:
                self._step_goal = None
                self.stance_status = "No foot placement is active."
            return
        if self._step_goal is not None or self._steps or self._step_phase is not None:
            raise ValueError("Foot placement is already active. You can ask Black Prince to stop moving.")
        if request.startswith("step-"):
            self._step_goal = StepGoal.from_request(request)
            self._stance_waiting = False
            self.stance_status = "Foot placement queued."
            return
        order, _, amount = request.partition(" ")
        direction = -1. if order.endswith("right") else 1.
        if order in ("turn-left", "turn-right"):
            goal = StanceGoal(lowering_m=.010, yaw_deg=direction * float(amount))
        elif order in ("shift-left", "shift-right"):
            goal = StanceGoal(lateral_m=direction * .025, lowering_m=.012)
        elif order == "lean-forward":
            goal = StanceGoal(forward_m=.027, lowering_m=.012)
        elif order == "center":
            goal = StanceGoal(lowering_m=.006)
        else:
            raise ValueError("Unsupported standing movement.")
        self.stance = goal
        self.stance_status = "Standing movement queued."
        self._stance_waiting = True
        self._stance_move = None

    def settle_initial_pose(self):
        """Resolve a certified standing pose before the renderer publishes it."""
        self._submit("IDLE", (0., 0.))
        for _ in range(int(8. / MAX_DT_S) + 1):
            feedback = OralMotor.tick(self.motor, MAX_DT_S)
            if feedback.status == "reached":
                self.motor.hair.reset(self.motor.hair.sample(self.motor.state.pose.transforms))
                return
            if feedback.status == "failed":
                break
        raise ValueError("The desktop motor could not establish its standing pose.")

    def _submit(self, state, gaze):
        pitch, yaw, brow, cheek = _ATTENTION.get(state, _ATTENTION["IDLE"])
        x, y = gaze
        sway = sin(tau * self._elapsed / 9.5 + .65)
        # Feed the same gaze direction to eyes, neck and trunk at different gains.
        turn = max(-1., min(1., x + yaw / 12.))
        eye = EyeGoal(7. * x + .7 * sway, 4. * y)
        eyes = OcularMove(eye, eye).compile(self.anatomy).objectives
        face = FaceSide(inner_raise=brow, cheek_raise=cheek)
        face_goals = FaceMove(face, face).compile().objectives
        breath = .46 + .28 * sin(tau * self._elapsed / 4.6 + 1.)
        stance = self.stance or StanceGoal(lateral_m=.003 * sway, lowering_m=.006, yaw_deg=2. * turn)
        pitch_lean = 90. * stance.forward_m
        goal = CoreGoal(chest_deg=(breath * 1.5 + .2 * pitch_lean, .7 * turn, 0.),
                        spine_deg=(1. + .30 * pitch + pitch_lean, 5.0 * turn, 1.5 * sway), breath=breath)
        move = goal.compile(neck_deg=(pitch * .28, 3. * turn, .4 * sway),
                            head_deg=(pitch + 2. * y, 8. * turn, 1.6 * sway),
                            speed=.31, extras=_resting_arms(self.anatomy, sway, turn) + eyes + face_goals)
        hips = {HIPS, *(chain[0] for chain in self.anatomy.leg_chains.values())}
        move = replace(move, objectives=tuple(target for target in move.objectives if target.goal.joint not in hips)
                       + stance.objectives())
        feedback = self.motor.submit(_OWNER, move)
        if feedback.status != "accepted":
            if self._stance_waiting:
                self.stance_status = "Standing movement could not be planned within the support limits."
                self._stance_waiting = False
                self.stance = None
                self._next_goal = self._elapsed + .5
                return
            raise ValueError(f"The desktop pose was refused ({feedback.status}).")
        if self._stance_waiting:
            self._stance_move = move.command_id
            self.stance_status = "Standing movement in progress."
            self._stance_waiting = False
        self._next_goal = self._elapsed + 1.15
        self._last_state = state

    def _submit_step(self):
        if self._step_goal is not None:
            goal, self._step_goal = self._step_goal, None
            try:
                self._steps = plan_steps(self.anatomy, self.motor.state.joints, goal)
            except ValueError as error:
                self.stance_status = f"Foot placement could not be planned. {error}"
                self._next_goal = self._elapsed + .5
                return
        phase, *remaining = self._steps
        move = phase.compile()
        feedback = self.motor.submit(_OWNER, move)
        if feedback.status != "accepted":
            self._steps = ()
            self._step_phase = None
            self._stop_steps = False
            self.stance_status = f"Foot placement halted by the motor at {phase.label}."
            return
        self._steps = tuple(remaining)
        self._step_phase = phase
        if not self._stop_steps:
            self.stance_status = f"Foot placement in progress: {phase.label}."

    def _finish_step(self):
        phase, self._step_phase = self._step_phase, None
        if self._stop_steps and phase.label.startswith(("place ", "transfer ")):
            self._steps = (phase.settle(),)
        if self._steps:
            return
        self.stance = phase.stance
        self.stance_status = ("Foot placement stopped with both feet on the reference ground." if self._stop_steps
                              else "Foot placement reached its target with both feet on the reference ground.")
        self._stop_steps = False

    def update(self, elapsed, state, gaze, speech, *, hair_enabled):
        elapsed = min(.125, max(0., elapsed))
        self._elapsed += elapsed
        gaze = tuple(min(1., max(-1., float(value))) for value in gaze)
        smoothing = 1. - exp(-5. * elapsed)
        self._gaze = tuple(prior + (target - prior) * smoothing for prior, target in zip(self._gaze, gaze))
        if not self.motor.active:
            if self._step_goal is not None or self._steps:
                self._submit_step()
            elif self._stance_waiting or state != self._last_state or self._elapsed >= self._next_goal:
                self._submit(state, self._gaze)
        if self.motor.settings.enabled != hair_enabled:
            self.motor.settings = replace(self.motor.settings, enabled=hair_enabled)
            if hair_enabled:
                self.motor.hair.reset(self.motor.hair.sample(self.motor.state.pose.transforms))
        # The motor caps one step at 50 ms. Give explicit standing requests a
        # second bounded step at low render cadence, while simulating hair once.
        if (self._stance_move is not None or self._step_phase is not None) and elapsed > MAX_DT_S:
            partial = OralMotor.tick(self.motor, min(MAX_DT_S, elapsed - MAX_DT_S))
            if partial.status == "failed":
                raise ValueError("The UES motor rejected a standing pose sample.")
        if hair_enabled:
            feedback = self.motor.tick(elapsed)
            pose = self.motor.rig_frame().state.pose.transforms
        else:
            # The same UES scheduler publishes the body pose. Skip the secondary simulation.
            feedback = OralMotor.tick(self.motor, elapsed)
            pose = self.motor.state.pose.transforms
        if feedback is not None and feedback.status == "failed":
            raise ValueError("The UES motor rejected a desktop pose sample.")
        if feedback is not None and self._stance_move == feedback.command_id and feedback.status == "reached":
            self._stance_move = None
            if self._step_goal is None:
                self.stance_status = "Standing movement reached its target with both foot anchors held."
        if feedback is not None and self._step_phase is not None and feedback.status == "reached":
            self._finish_step()

        snapshot = self.motor.state
        _, face = self.anatomy.facial_channels(snapshot)
        cheek = (face["left"]["cheek_raise"] + face["right"]["cheek_raise"]) / 2.
        brow = (face["left"]["inner_raise"] + face["right"]["inner_raise"]) / 2.
        eyes, _ = self.anatomy.channels(snapshot)
        # Blink is a short render-side visual output over the existing UES lid carrier.
        blink_phase = (self._elapsed + 1.4) % 4.25
        blink = max(0., 1. - abs(blink_phase - 2.52) / .155)
        closure = max(blink, max(channel[2] for channel in eyes.values()))
        level = min(1., max(0., speech)) if state == "SPEAKING" and isfinite(speech) else 0.
        self._mouth += (level - self._mouth) * (1. - exp(-14. * elapsed))
        return pose, {
            "uesBreath": self.anatomy.breath(snapshot), "blink": closure,
            "aa": .66 * self._mouth, "happy": .26 * cheek, "surprised": .24 * brow,
        }
