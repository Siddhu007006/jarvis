from dataclasses import replace
import unittest

import numpy as np

from BlackPrince.arm22.profile import ElbowGoal
from BlackPrince.hand23.profile import DIGITS,HandGoal,HandMove,curl,engine as earlier
from BlackPrince.hand23r1.arch import Anatomy,engine
from BlackPrince.hand23r1.grasp import (
    Anchored, ObjectGoal, arm_wrist, clear_closure, feedback, place_wrist, seat, supported_plan, wrap_targets,
)
from BlackPrince.shoulder21.profile import ShoulderGoal
from BlackPrince.ues.anatomy import Transform,load_anatomy,rotate,sub


class R1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body=load_anatomy()
        cls.model=Anatomy(cls.body)

    def test_flat_arch_exact_and_centerline_tangent_continuous(self):
        for h in self.model.hands.values():
            u=np.linspace(-.036,.036,73)
            points=.073*np.array(h.axis)+np.outer(u,h.radial)
            result,_,_=h.arch(points,(0.,0.))
            self.assertTrue(np.array_equal(points,result))
            shaped,theta,_=h.arch(points,(23.,15.))
            slope=np.diff(shaped@h.palmar)/.001
            self.assertLess(float(np.max(abs(np.diff(slope)))),.035)
            self.assertGreater(abs(theta[0]),abs(theta[-1]))

    def test_mcp_warp_matches_palmar_field_and_finger_link_lengths(self):
        h=self.model.hands["left"]
        pose=HandGoal(palm=(23.,15.),fingers=curl(.41))
        rest=HandGoal(fingers=pose.fingers)
        for d in DIGITS:
            expected=h.arch(h.local(d,rest)[0].position_m,pose.palm)[0][0]
            self.assertTrue(np.allclose(h.local(d,pose)[0].position_m,expected))
            self.assertEqual(h.local(d,pose)[1:],h.local(d,rest)[1:])

    def test_pure_non_palm_motion_matches_published_chart(self):
        left=HandGoal((30.,8.),fingers=curl(.68),thumb=(20.,16.,18.,29.,36.))
        q=engine(self.body)
        h=earlier(self.body)
        q.submit("test",HandMove(left=left,speed=.50).compile(q))
        h.submit("test",HandMove(left=left,speed=.50).compile(h))
        while q.active or h.active:
            q.tick(.05)
            h.tick(.05)
        self.assertEqual(q.state.pose.transforms,h.state.pose.transforms)
        q.reset("test")
        self.assertEqual(q.state.pose.transforms,self.body.fk())

    def test_fixed_fixture_survives_reposition_and_rotation(self):
        f=self.model.hands["right"]
        s=ShoulderGoal(63.,47.,13.)
        e=ElbowGoal(88.,22.)
        w=arm_wrist(self.model,"right",s,e)
        obj=Anchored(seat(f,ObjectGoal("box",.025,.040,27.)),w)
        alternate=arm_wrist(self.model,"right",s,replace(e,flexion_deg=65.))
        for wrist in (alternate,w):
            local=obj.at(wrist)
            expected=obj.wire()["world_center_m"]
            self.assertLess(float(np.linalg.norm(np.array(wrist.point(local.center))-expected)),1e-10)
        self.assertGreater(float(np.linalg.norm(np.array(obj.at(alternate).center)-obj.at(w).center)),.02)

    def test_place_reports_unreachable_and_uses_shared_arm(self):
        side="left"
        s=ShoulderGoal(66.,47.,3.)
        e=ElbowGoal(87.,28.)
        wrist=arm_wrist(self.model,side,s,e)
        result=place_wrist(self.model,side,wrist.position_m,wrist.orientation_xyzw,s,replace(e,flexion_deg=78.))
        self.assertEqual(result[-1]["status"],"REACHED")
        blocked=place_wrist(self.model,side,(1.,1.,1.4),wrist.orientation_xyzw,s,e)
        self.assertEqual(blocked[-1]["status"],"UNREACHABLE")

    def test_shapes_and_orientation_affect_multiple_joint_targets(self):
        h=self.model.hands["left"]
        neutral=HandGoal()
        s=ObjectGoal("cylinder",.022,.041)
        normal=wrap_targets(h,neutral,"index",seat(h,s))
        tilted=wrap_targets(h,neutral,"index",seat(h,replace(s,angle_deg=28.)))
        bumped=wrap_targets(h,neutral,"index",seat(h,replace(s,kind="box",radius_m=.017)))
        self.assertEqual(normal.shape,(3,3))
        self.assertGreater(float(np.linalg.norm(normal-tilted)),.004)
        self.assertGreater(float(np.linalg.norm(normal-bumped)),.004)

    def test_closure_limit_rejects_a_witness_crossing(self):
        h=self.model.hands["left"]
        neutral=HandGoal()
        target=HandGoal(fingers=curl(.8),thumb=(20.,35.,15.,30.,30.))
        obj=seat(h,ObjectGoal("sphere",.030,.040))
        class Witness:
            def prepare(self,digit,pose):
                return lambda other:np.asarray([
                    obj.center if other.fingers[0][0]>22. else (.2,.2,.2)])
        dropped=clear_closure(h,Witness(),neutral,target,obj)
        self.assertLessEqual(dropped.fingers[0][0],22.)
        self.assertGreater(dropped.fingers[0][0],20.)
        self.assertLess(dropped.fingers[0][0],target.fingers[0][0])

    def test_plan_retains_approach_and_terminal_diagnostics(self):
        for side in ("left","right"):
            plan=supported_plan(self.model,side,ObjectGoal("cylinder",.024,.046,17.))
            self.assertEqual(plan.placement["status"],"REACHED")
            self.assertEqual(plan.placement["approach"]["status"],"REACHED")
            self.assertIsNotNone(plan.seat_hand)
            self.assertIn(plan.proxy["static_status"],("UNREACHED","PROXY_OVERLAP","STATIC_CONTACT"))
            self.assertEqual(set(plan.proxy["digits"]),set((*DIGITS,"thumb")))
