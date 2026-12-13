import unittest

from BlackPrince.core_body.profile import CoreGoal, CoreMotor
from BlackPrince.lower_leg.profile import KNEES, MAX_FLEXION, KneeGoal, LowerLegMotor, tibial_internal_deg
from BlackPrince.ues.anatomy import load_anatomy, norm, sub


class LowerLegTests(unittest.TestCase):
    def setUp(self):
        self.body = load_anatomy()

    def run_move(self, motor, command):
        feedback = motor.submit("test", command)
        self.assertEqual(feedback.status, "accepted", feedback)
        samples = []
        while motor.active:
            self.assertLess(len(samples), 180)
            feedback = motor.tick(1. / 30.)
            samples.append(motor.state.pose.transforms)
        self.assertEqual(feedback.status, "reached", feedback)
        return samples

    def test_unloaded_flexion_moves_ankles_backward_with_fixed_knees_and_exact_reset(self):
        motor = LowerLegMotor(self.body)
        initial = motor.state.pose.transforms
        motion = self.run_move(motor, KneeGoal(50., 50.).compile())
        toes = ("joint.left_foot", "joint.right_foot")
        for side, knee, foot in zip(("left", "right"), KNEES, toes, strict=True):
            baseline = initial[foot].position_m
            last = motion[-1][foot].position_m
            self.assertGreater(last[1] - baseline[1], .26, side)
            self.assertGreater(last[2] - baseline[2], .1, side)
            for frame in motion:
                self.assertAlmostEqual(norm(sub(frame[foot].position_m, frame[knee].position_m)),
                                       norm(sub(baseline, initial[knee].position_m)), places=8)
                self.assertEqual(frame[knee].position_m, initial[knee].position_m)
            self.assertLess(max(norm(sub(a[foot].position_m, b[foot].position_m))
                                for a, b in zip(motion, motion[1:])), .06)
        self.assertAlmostEqual(motion[-1][toes[0]].position_m[1], motion[-1][toes[1]].position_m[1], places=4)
        motor.reset("test")
        self.assertEqual(dict(initial), dict(motor.state.pose.transforms))

    def test_unselected_knee_holds_and_core_build_is_unchanged(self):
        command = CoreGoal(left_hip_deg=(11., 2., 0.), pelvis_deg=(0., 2., 0.), breath=.5).compile()
        base = CoreMotor(self.body)
        extended = LowerLegMotor(self.body)
        a = self.run_move(base, command)
        b = self.run_move(extended, command)
        self.assertEqual(a, b)
        self.run_move(extended, KneeGoal(left_deg=33.).compile())
        right = extended.state.pose.transforms["joint.right_foot"]
        self.run_move(extended, KneeGoal(left_deg=45.).compile())
        self.assertEqual(right, extended.state.pose.transforms["joint.right_foot"])
        self.assertAlmostEqual(extended.kinematics.anatomy.knees(extended.state)[KNEES[0]], 45.)

    def test_knee_envelope_and_wire(self):
        command = KneeGoal(22., MAX_FLEXION)
        self.assertEqual(KneeGoal.from_wire(command.to_wire()), command)
        for value in (-1., 66., float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                KneeGoal(left_deg=value)
        self.assertEqual(tibial_internal_deg(0.), 0.)
        self.assertGreater(tibial_internal_deg(25.), tibial_internal_deg(10.))
        self.assertEqual(tibial_internal_deg(65.), 3.)
