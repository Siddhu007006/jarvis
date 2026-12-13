"""Portable arm-controller checks using the pinned canonical skeleton."""
from random import Random
import unittest

from BlackPrince.arm22.profile import ArmMove, ElbowGoal, engine
from BlackPrince.shoulder21.profile import ShoulderGoal, ShoulderMove, engine as shoulder_engine, key
from BlackPrince.ues.anatomy import load_anatomy, norm, sub


class ArmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body = load_anatomy()

    def setUp(self):
        self.motor = engine(self.body)
        self.profile = self.motor.kinematics.anatomy

    def drive(self, request, sample=lambda:None):
        self.assertEqual(self.motor.submit("test",request.compile(self.motor)).status,"accepted")
        for i in range(180):
            if not self.motor.active:
                break
            self.motor.tick(.04)
            sample()
        self.assertEqual(self.motor.feedback.status,"reached")

    def test_versioned_request_roundtrip_and_invalid_input(self):
        move = ArmMove(ElbowGoal(101.,-34.),right_shoulder=ShoulderGoal(112.,45.))
        self.assertEqual(ArmMove.from_wire(move.to_wire()),move)
        data = move.to_wire()
        data["angle_unit"] = "rad"
        with self.assertRaises(ValueError):
            ArmMove.from_wire(data)
        for values in ((False,0.),(float("nan"),0.),(-1.,0.),(139.,0.),(80.,float("inf"))):
            with self.assertRaises(ValueError):
                ElbowGoal(*values)

    def test_at_bind_and_reset_restoration(self):
        self.assertEqual(self.motor.state.pose.transforms,self.body.fk())
        self.drive(ArmMove(ElbowGoal(98.,3.),ElbowGoal(61.,-50.)))
        self.motor.reset("test")
        self.assertEqual(self.motor.state.pose.transforms,self.body.fk())

    def test_independent_left_and_right_hinges(self):
        # As flexion increases with the humerus fixed, both wrists initially go forward.
        for side, other in (("left","right"),("right","left")):
            self.motor.reset("test")
            goal = ArmMove(**{side:ElbowGoal(120.,25.)})
            self.drive(goal)
            actual = self.motor.state.pose.transforms
            self.assertEqual(actual[key(other,"hand")],self.body.fk()[key(other,"hand")])
            self.assertLess(actual[key(side,"hand")].position_m[1],-.15)
            measured = self.profile.feedback(self.motor.state)["sides"][side]
            self.assertAlmostEqual(measured["measured_flexion_deg"],120.,places=8)
            self.assertAlmostEqual(measured["measured_pronation_deg"],25.,places=8)

    def test_roll_preserves_wrist_location_and_helper_head(self):
        self.drive(ArmMove(ElbowGoal(87.,65.),ElbowGoal(89.,60.)))
        first = self.motor.state.pose.transforms
        self.drive(ArmMove(ElbowGoal(87.,-65.),ElbowGoal(89.,-64.)))
        last = self.motor.state.pose.transforms
        for frame in self.profile.arms.values():
            self.assertLess(norm(sub(first[frame.hand].position_m,last[frame.hand].position_m)),1e-10)
            self.assertLess(norm(sub(first[frame.twist].position_m,last[frame.twist].position_m)),1e-10)
            self.assertNotEqual(first[frame.hand].orientation_xyzw,last[frame.hand].orientation_xyzw)
            self.assertNotEqual(first[frame.twist].orientation_xyzw,last[frame.twist].orientation_xyzw)
            self.assertLess(norm(sub(first[frame.lower].position_m,last[frame.lower].position_m)),1e-12)
            self.assertLess(norm(sub(first[frame.lower].orientation_xyzw,
                                     last[frame.lower].orientation_xyzw)),1e-12)

    def test_pose_dependent_constraints_and_busy_actuation(self):
        self.assertRaises(ValueError,ArmMove(ElbowGoal(138.,-67.)).compile,self.motor)
        self.assertRaises(ValueError,ArmMove(ElbowGoal(138.,82.)).compile,self.motor)
        self.assertRaises(ValueError,ArmMove(ElbowGoal(0.,-65.)).compile,self.motor)
        self.assertRaises(ValueError,ArmMove().compile,self.motor)
        self.assertEqual(self.motor.submit("test",ArmMove(ElbowGoal(75.,-65.)).compile(self.motor)).status,"accepted")
        self.assertRaises(ValueError,ArmMove(ElbowGoal(75.,65.)).compile,self.motor)

    def test_shoulder_only_matches_previous_profile(self):
        shoulder = shoulder_engine(self.body)
        goal_a,goal_b = ShoulderGoal(128.,33.,14.),ShoulderGoal(46.,83.,-13.)
        self.drive(ArmMove(left_shoulder=goal_a,right_shoulder=goal_b))
        move = ShoulderMove(goal_a,goal_b).compile(shoulder)
        shoulder.submit("test",move)
        while shoulder.active:
            shoulder.tick(.05)
        for k in self.body.segments:
            a = shoulder.state.pose.transforms[k]
            b = self.motor.state.pose.transforms[k]
            self.assertLess(norm(sub(a.position_m,b.position_m)),1e-12)
            self.assertLess(norm(sub(a.orientation_xyzw,b.orientation_xyzw)),1e-12)

    def test_bilateral_combined_unseen_continuous_goals(self):
        rng = Random(162202)
        count = 0
        def sample():
            nonlocal count
            count += 1
            state = self.motor.state
            feedback = self.profile.feedback(state)["sides"]
            for side, frame in self.profile.arms.items():
                f = feedback[side]
                g = f["objective_deg"]
                a,b = f["pronation_limits_deg"]
                self.assertLessEqual(a-1e-6,g["pronation_deg"])
                self.assertLessEqual(g["pronation_deg"],b+1e-6)
                self.assertAlmostEqual(g["flexion_deg"],f["measured_flexion_deg"],places=8)
                self.assertAlmostEqual(g["pronation_deg"],f["measured_pronation_deg"],places=8)
                d = sub(state.pose.transforms[frame.lower].position_m,state.pose.transforms[frame.hand].position_m)
                self.assertAlmostEqual(norm(d),frame.length,places=8)
                self.assertEqual(state.pose.transforms["joint.left_foot"],self.profile.bind["joint.left_foot"])
        for _ in range(8):
            arms = [ElbowGoal(rng.uniform(16.,135.),rng.uniform(-54.,69.)) for _ in range(2)]
            shoulders = [ShoulderGoal(rng.uniform(41.,123.),rng.uniform(13.,87.),rng.uniform(-15.,15.)) for _ in range(2)]
            self.drive(ArmMove(*arms,*shoulders),sample)
        self.assertGreater(count,100)

    def test_boundaries_through_complete_interpolated_curves(self):
        for f,end in ((0.,0),(138.,1),(20.,0),(138.,0),(0.,1)):
            goal = {s:ElbowGoal(f,frame.limits(f)[end]) for s,frame in self.profile.arms.items()}
            self.drive(ArmMove(**goal))
            for s, actual in self.profile.goals(self.motor.state).items():
                self.assertAlmostEqual(actual.pronation_deg,goal[s].pronation_deg,places=7)
