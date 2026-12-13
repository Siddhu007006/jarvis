"""Test the same generated suggestions and guided cases that drive the Lab."""
import unittest

from BlackPrince.ues.anatomy import IDENTITY_Q, load_anatomy, norm, sub
from BlackPrince.ues1.motion import ContinuousMotor
from BlackPrince.ues1.review import (
    CASES, LOCAL_DEMOS, DemoRun, diagnostic_envelope, positioned_move, probe_for, recommend,
)

LEFT, FOOT = "joint.left_hand", "joint.right_foot"


def finish(motor):
    for _ in range(420):
        feedback = motor.tick(.03)
        if not motor.active:
            return feedback
    raise AssertionError("Motion did not terminate")


class GuidedReviewTests(unittest.TestCase):
    def setUp(self):
        self.motor = ContinuousMotor(load_anatomy())
        self.kin = self.motor.kinematics
        self.bind = self.motor.state.pose.transforms

    def test_each_existing_actuator_gets_verified_cartesian_target(self):
        self.assertEqual(len(self.kin.actuators),14)
        for joint in self.kin.actuators:
            with self.subTest(joint=joint):
                points,move = recommend(self.motor,"test",(joint,),self.bind)
                original = probe_for(self.kin,joint).position(self.bind)
                self.assertGreater(norm(sub(points[0][1],original)),.0008)
                self.assertEqual(self.motor.submit("test",move).status,"accepted")
                self.assertEqual(finish(self.motor).status,"reached")
                self.assertFalse(all(j.orientation_xyzw==IDENTITY_Q for j in self.motor.state.joints.values()))
                self.motor.reset("test")

    def test_pair_verified_and_reached_as_one_request(self):
        start = probe_for(self.kin,LEFT).position(self.bind)
        previous = positioned_move(self.kin,self.bind,((LEFT,(start[0],start[1],start[2]-.020)),))
        self.assertEqual(self.motor.submit("test",previous).status,"accepted")
        self.assertEqual(finish(self.motor).status,"reached")
        points,move = recommend(self.motor,"test",(LEFT,FOOT),self.bind)
        self.assertEqual(len(points),2)
        self.assertEqual(self.motor.submit("test",move).status,"accepted")
        endpoint = finish(self.motor)
        self.assertEqual(endpoint.status,"reached")
        self.assertEqual(len(endpoint.residuals),2)
        self.assertTrue(all(r.reached for r in endpoint.residuals))

    def test_assess_is_read_only_and_uses_same_rejection(self):
        _,active = recommend(self.motor,"test",(LEFT,),self.bind)
        self.motor.submit("test",active)
        self.motor.tick(.1)
        before = self.motor.feedback
        snapshot = self.motor.state
        bad = positioned_move(self.kin,self.bind,((LEFT,(3.,0.,0.)),))
        result = self.motor.assess("test",bad)
        self.assertEqual(result.status,"unreachable")
        self.assertIs(self.motor.feedback,before)
        self.assertIs(self.motor.state,snapshot)
        self.assertEqual(self.motor.submit("test",bad).reason,result.reason)
        self.assertEqual(finish(self.motor).command_id,active.command_id)

    def test_outer_bound_contains_generated_points_for_each_actuator(self):
        for joint in self.kin.actuators:
            with self.subTest(joint=joint):
                points,_ = recommend(self.motor,"test",(joint,),self.bind)
                center,radius = diagnostic_envelope(self.kin,self.motor.state,joint,(joint,))
                self.assertGreater(radius,0.)
                self.assertLessEqual(norm(sub(points[0][1],center)),radius)

    def test_seven_demos_complete_with_real_motion_and_expected_events(self):
        expected = {
            "single": {"Following verified targets":"accepted","Demonstration complete":"reached"},
            "simultaneous": {"Demonstration complete":"reached"},
            "retarget": {"Mid-motion pose before reversal":"executing",
                         "Reversing toward a new target":"accepted","Demonstration complete":"reached"},
            "joint": {"Moving the selected joint":"accepted","Demonstration complete":"reached"},
            "controls":{"Pose held":"paused","Resumed":"accepted","Demonstration complete":"cancelled"},
            "constraint":{"Blocked crossing":"unreachable","Demonstration complete":"reached"},
            "reset":{"Moved away from bind":"reached","Reset to bind":"idle","Demonstration complete":"idle"},
        }
        for case in CASES:
            with self.subTest(case=case.key):
                joint = "joint.left_upper_arm" if case.key in LOCAL_DEMOS else LEFT
                run = DemoRun(self.motor,"test",case.key,joint)
                hold_count = 0
                for _ in range(700):
                    run.advance(self.motor.tick(.02),.02)
                    if run.phase=="reset_hold":
                        hold_count += 1
                        self.assertNotEqual(self.motor.state.pose.transforms,self.bind)
                    if run.status!="running":
                        break
                self.assertEqual(run.status,"complete",run.message)
                events = {e["event"]:e["feedback"] for e in run.events}
                for name,status in expected[case.key].items():
                    self.assertEqual(events[name]["status"],status)
                if case.key=="simultaneous":
                    self.assertEqual(len(events["Demonstration complete"]["residuals"]),2)
                if case.key=="constraint":
                    self.assertLessEqual(abs(events["Demonstration complete"]["clearance"][0]["distance_m"]),.0005)
                if case.key=="reset":
                    self.assertGreaterEqual(hold_count,25)
                    self.assertEqual(self.motor.state.pose.transforms,self.bind)


if __name__=="__main__":
    unittest.main()
