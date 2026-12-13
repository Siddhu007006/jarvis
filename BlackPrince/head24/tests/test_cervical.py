from random import Random
import unittest

import numpy as np

from BlackPrince.arm22.profile import ArmMove, ElbowGoal, ShoulderGoal
from BlackPrince.head24.profile import CHEST, HEAD, LIMITS, NECK, CervicalMove, engine
from BlackPrince.ues.anatomy import inverse, load_anatomy, rotate, sub


class CervicalTests(unittest.TestCase):
    def setUp(self):
        self.motor = engine(load_anatomy())
        self.body = self.motor.kinematics.anatomy

    def advance(self):
        for _ in range(200):
            if not self.motor.active:
                return self.motor.feedback
            self.motor.tick(.04)
        self.fail("Motor did not settle")

    def run_move(self, command):
        self.assertEqual(self.motor.submit("test",command).status,"accepted")
        self.assertEqual(self.advance().status,"reached")

    def test_all_axis_bounds_and_independence(self):
        for k, limits in LIMITS.items():
            for i, limit in enumerate(limits):
                for s in (-1,1):
                    target = tuple(float(s*limit) if i==j else 0. for j in range(3))
                    self.run_move(CervicalMove(**{k.split(".")[-1]+"_deg":target}).compile())
                    pose = self.motor.state.pose.transforms
                    self.assertNotEqual(pose[k].orientation_xyzw,self.body.bind[k].orientation_xyzw)
                    for parent in self.body.ancestors(k):
                        self.assertEqual(pose[parent],self.body.bind[parent])
                    self.motor.reset("test")
                    self.assertEqual(self.motor.state.pose.transforms,self.body.bind)

    def test_pose_dependent_limits_and_input_contract(self):
        for values in ((24.,10.,0.),(0.,18.,9.),(float("nan"),0.,0.),(True,0.,0.)):
            with self.assertRaises(ValueError):
                CervicalMove(neck_deg=values).compile()
        self.assertEqual(self.motor.state.pose.transforms,self.body.bind)

    def test_versioned_objective_round_trip(self):
        move = CervicalMove(neck_deg=(6.,-7.,5.),head_deg=(8.,-12.,3.))
        self.assertEqual(CervicalMove.from_wire(move.to_wire()),move)
        with self.assertRaises(ValueError):
            CervicalMove.from_wire({**move.to_wire(),"angle_unit":"rad"})

    def test_chest_and_bilateral_arm_preserve_local_head_attachments(self):
        extra = ArmMove(ElbowGoal(42.,-15.),ElbowGoal(56.,-10.),
                        ShoulderGoal(elevation_deg=108.,plane_deg=74.),
                        ShoulderGoal(elevation_deg=103.)).compile(self.motor)
        self.run_move(CervicalMove((4.,8.,-4.),(8.,-19.,5.),(2.,7.,0.)).compile(extra.objectives))
        pose = self.motor.state.pose.transforms
        for k in (NECK,HEAD,CHEST,"joint.left_lower_arm","joint.right_lower_arm"):
            self.assertNotEqual(pose[k],self.body.bind[k])
        for k in ("helper.eye_l","helper.eye_r"):
            p, h = pose[k], pose[HEAD]
            local = rotate(inverse(h.orientation_xyzw),sub(p.position_m,h.position_m))
            self.assertTrue(np.allclose(local,self.body.segments[k].rest.position_m,atol=1e-8))

    def test_generated_points_and_behind_rejection(self):
        rng = Random(241329)
        for _ in range(12):
            point = self.body.target_point(rng.uniform(-35.,35.), rng.uniform(-18.,18.),rng.uniform(.35,2.))
            neck, head, observed = self.body.aim(point,self.motor.state)
            self.run_move(CervicalMove(neck,head).compile())
            self.assertLess(self.body.error_deg(self.motor.state.pose.transforms,point),.35)
            self.assertLess(observed,.35)
        with self.assertRaisesRegex(ValueError,"outside"):
            self.body.aim(self.body.target_point(160.,0.),self.motor.state)

    def test_midflight_retarget_continuity(self):
        self.assertEqual(self.motor.submit("test",CervicalMove(head_deg=(3.,24.,1.),speed=.25).compile()).status,"accepted")
        for _ in range(6):
            self.motor.tick(.035)
        snapshot = self.motor.state
        expected = self.motor._active.curve.sample(self.motor._active.elapsed)
        result = self.motor.submit("test",CervicalMove(head_deg=(7.,-15.,4.),speed=.36).compile())
        actual = self.motor._active.curve.sample(0.)
        self.assertEqual(result.status,"accepted")
        self.assertIs(self.motor.state,snapshot)
        for a,b in zip(expected,actual):
            self.assertTrue(np.allclose(a,b,atol=1e-10))
        self.assertEqual(self.advance().status,"reached")

    def test_pause_resume_cancel_and_reset(self):
        self.motor.submit("test",CervicalMove(neck_deg=(10.,8.,6.)).compile())
        self.motor.tick(.05)
        self.assertEqual(self.motor.pause("test").status,"pausing")
        for _ in range(120):
            if self.motor.feedback.status=="paused":
                break
            self.motor.tick(.04)
        self.assertEqual(self.motor.feedback.status,"paused")
        snapshot = self.motor.state
        self.motor.tick(.04)
        self.assertIs(self.motor.state,snapshot)
        self.assertEqual(self.motor.resume("test").status,"accepted")
        self.motor.cancel("test")
        self.assertEqual(self.advance().status,"cancelled")
        self.motor.reset("test")
        self.assertEqual(self.motor.state.pose.transforms,self.body.bind)

    def test_prior_finger_carriers_can_share_cervical_snapshot(self):
        hand = self.body.hands["left"]
        from BlackPrince.hand23.profile import HandGoal, curl
        from BlackPrince.ues.motor import JointGoal
        from BlackPrince.ues1.kinematics import Target
        goals = hand.encode(HandGoal(fingers=curl(.45)))
        extra = tuple(Target(JointGoal(k,v)) for k,v in goals.items())
        self.run_move(CervicalMove((5.,8.,1.),(9.,-3.,0.),(3.,2.,1.)).compile(extra))
        self.assertGreater(self.body.hand_goals(self.motor.state)["left"].fingers[1][0],0)


if __name__=="__main__":
    unittest.main()
