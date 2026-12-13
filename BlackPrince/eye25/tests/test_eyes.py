from random import Random
import unittest

import numpy as np

from BlackPrince.eye25.profile import EYES, EyeGoal, OcularMove, engine
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.ues.anatomy import load_anatomy


class Eyes(unittest.TestCase):
    def setUp(self):
        self.motor = engine(load_anatomy())
        self.model = self.motor.kinematics.anatomy

    def submit(self, request, head=None):
        extra = () if head is None else head.compile().objectives
        outcome = self.motor.submit("unit",request.compile(self.model,extra))
        self.assertEqual(outcome.status,"accepted",outcome)
        return outcome

    def finish(self):
        errors = []
        for _ in range(180):
            if not self.motor.active:
                self.assertEqual(self.motor.feedback.status,"reached")
                return errors
            self.motor.tick(.025)
            row = self.model.feedback(self.motor.state)
            if row["point_m"]:
                errors.append(max(x["fixation_error_deg"] for x in row["sides"].values()))
        self.fail("Did not finish")

    def test_eyes_are_independent_and_pivots_are_fixed(self):
        for i in (0,1):
            side = ("left","right")[i]
            for angle in ((12.,0.),(0.,-9.),(-8.,5.)):
                self.submit(OcularMove(**{side:EyeGoal(*angle)}))
                self.finish()
                pose = self.motor.state.pose.transforms
                self.assertEqual(pose[EYES[1-i]],self.model.bind[EYES[1-i]])
                self.assertEqual(pose[EYES[i]].position_m,self.model.bind[EYES[i]].position_m)
                self.assertNotEqual(pose[EYES[i]].orientation_xyzw,self.model.bind[EYES[i]].orientation_xyzw)
                self.motor.reset("unit")
                self.assertEqual(self.motor.state.pose.transforms,self.model.bind)

    def test_near_far_and_random_binocular_points(self):
        rng = Random(7726)
        differences = []
        for d in (.25,1.8):
            point = self.model.point(0.,0.,d)
            self.submit(OcularMove(point_m=point,fixation=True))
            self.finish()
            row = self.model.feedback(self.motor.state)
            self.assertLess(max(a["fixation_error_deg"] for a in row["sides"].values()),1e-4)
            differences.append(abs(row["sides"]["left"]["angles_deg"][0]-row["sides"]["right"]["angles_deg"][0]))
        self.assertGreater(differences[0],4*differences[1])
        for _ in range(9):
            p = self.model.point(rng.uniform(-7.,7.),rng.uniform(-5.,5.),rng.uniform(.44,1.8))
            self.submit(OcularMove(point_m=p,fixation=True))
            self.finish()
            self.assertLess(max(self.model.error_deg(self.motor.state,k,p) for k in EYES),1e-4)

    def test_tracking_held_during_head_motion_and_retarget(self):
        point = self.model.point(1.,1.,.8)
        self.submit(OcularMove(point_m=point,fixation=True))
        self.finish()
        self.submit(OcularMove(),CervicalMove(neck_deg=(3.,1.,0.),head_deg=(2.,5.,1.)))
        for _ in range(6):
            self.motor.tick(.025)
        state = self.motor.state
        self.assertLess(max(self.model.error_deg(state,k,point) for k in EYES),1e-4)
        p = self.model.point(-3.,1.5,.85)
        self.submit(OcularMove(point_m=p,fixation=True))
        self.assertIs(self.motor.state,state)
        self.assertLess(max(self.finish()),1e-4)

    def test_bound_and_failed_update_preserve_plan(self):
        with self.assertRaises(ValueError):
            EyeGoal(12.,2.)
        with self.assertRaises(ValueError):
            EyeGoal(closure=1.02)
        self.submit(OcularMove(left=EyeGoal(5.),right=EyeGoal(5.)))
        previous = self.motor.feedback
        with self.assertRaisesRegex(ValueError,"eye envelopes"):
            self.motor.submit("unit",OcularMove(point_m=self.model.point(33.,0.,.8),fixation=True).compile(self.model))
        self.assertIs(self.motor.feedback,previous)
        self.finish()

    def test_lid_control_and_downward_follow(self):
        self.submit(OcularMove(left=EyeGoal(closure=1.),right=EyeGoal(lift_deg=-6.,closure=.5)))
        self.finish()
        s = self.model.feedback(self.motor.state)["sides"]
        self.assertEqual(s["left"]["closure"],1.)
        self.assertGreater(s["right"]["closure"],.5)
        self.assertLess(s["right"]["closure"],.65)
        self.motor.reset("unit")
        self.assertEqual(self.model.feedback(self.motor.state)["sides"]["right"]["closure"],0.)

    def test_cancel_and_repeat_reset(self):
        for _ in range(3):
            self.submit(OcularMove(left=EyeGoal(4.,2.,.6)))
            self.motor.tick(.02)
            self.motor.cancel("unit")
            for _ in range(150):
                self.motor.tick(.03)
                if not self.motor.active:
                    break
            self.assertEqual(self.motor.feedback.status,"cancelled")
            self.motor.reset("unit")
            self.assertEqual(self.motor.state.pose.transforms,self.model.bind)


if __name__=="__main__":
    unittest.main()
