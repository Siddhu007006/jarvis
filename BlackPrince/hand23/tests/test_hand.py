from dataclasses import replace
from math import radians
from random import Random
import unittest

import numpy as np

from BlackPrince.arm22.profile import ArmMove,ElbowGoal,engine as arm_engine
from BlackPrince.hand23.contact import Primitive, fingertip, fixture, object_pose, oppose, palm_orientation, preshape
from BlackPrince.hand23.profile import DIGITS,HandGoal,HandMove,curl,engine
from BlackPrince.shoulder21.profile import ShoulderGoal,about
from BlackPrince.ues.anatomy import IDENTITY_Q,load_anatomy,norm,sub
from BlackPrince.ues1.motion import Move


class HandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body=load_anatomy()

    def setUp(self):
        self.m=engine(self.body)
        self.profile=self.m.kinematics.anatomy
        self.left=self.profile.hands["left"]

    def reach(self,move):
        batch=move.compile(self.m)
        result=self.m.submit("test",batch)
        self.assertEqual(result.status,"accepted")
        seen=0
        while self.m.active and seen<220:
            self.m.tick(.05)
            self.profile.hand_goals(self.m.state)
            seen+=1
        self.assertEqual(self.m.feedback.status,"reached")
        return seen

    def test_schema_and_wrist_limits(self):
        pose=HandGoal((44.,8.),(21.,7.),curl(.62),(-10.,-12.,44.,38.,25.))
        self.assertEqual(HandGoal.from_wire(pose.wire()),pose)
        rebuilt=self.left.decode(self.left.encode(pose))
        self.assertAlmostEqual(rebuilt.thumb[2],pose.thumb[2],places=7)
        for goal in (lambda:HandGoal(wrist=(58.,20.)),lambda:HandGoal(palm=(float("nan"),0.)),
                     lambda:HandGoal().finger("index",-13.,0.,0.,0.)):
            with self.assertRaises(ValueError):
                goal()

    def test_single_digit_and_independent_joint_scope(self):
        bind=self.m.state.pose.transforms
        h=HandGoal().finger("index",0.,75.,0.,0.)
        self.reach(HandMove(left=h))
        state=self.m.state.pose.transforms
        chain=self.left.digits["index"]
        self.assertLess(norm(sub(state[chain[0]].position_m,bind[chain[0]].position_m)),1e-11)
        self.assertGreater(norm(sub(state[chain[-1]].position_m,bind[chain[-1]].position_m)),.01)
        for d in ("thumb","middle","little","ring"):
            k=self.left.digits[d][0]
            self.assertLess(norm(sub(state[k].position_m,bind[k].position_m)),1e-11)
        self.assertEqual(state[self.profile.hands["right"].wrist],bind[self.profile.hands["right"].wrist])

    def test_palm_moves_mcp_bases_without_bending_the_local_finger_hinges(self):
        pose=HandGoal(palm=(22.,14.))
        xy=[norm(sub(self.left.local(d,pose)[0].position_m,self.left.local(d,HandGoal())[0].position_m))
            for d in DIGITS]
        self.assertGreater(xy[-1],.007)
        self.assertGreater(xy[-1],xy[0])
        for digit in DIGITS:
            self.assertEqual(self.left.local(digit,pose)[1:],self.left.local(digit,HandGoal())[1:])

    def test_combined_all_24_carriers_and_link_lengths_through_motion(self):
        wrist=(28.,11.)
        arm=ArmMove(ElbowGoal(78.,-42.),ElbowGoal(119.,21.),ShoulderGoal(70.,41.,9.),ShoulderGoal(64.,62.,-5.))
        pose=HandGoal(wrist,(14.,9.),curl(.84,splay=13.),(27.,33.,38.,20.,29.))
        request=HandMove(pose,replace(pose,wrist=(-38.,-9.)),arm)
        self.assertEqual(len(request.compile(self.m).objectives),24)
        self.assertGreater(self.reach(request),10)
        for h in self.profile.hands.values():
            poses=self.m.state.pose.transforms
            for chain in h.digits.values():
                for a,b in zip(chain,chain[1:]):
                    self.assertAlmostEqual(norm(sub(poses[a].position_m,poses[b].position_m)),
                                           norm(self.profile.segments[b].rest.position_m),places=8)

    def test_arm_only_pose_parity(self):
        arm=ArmMove(ElbowGoal(83.,-52.),ElbowGoal(102.,-4.),ShoulderGoal(62.,47.,3.),
                    ShoulderGoal(77.,43.,-9.))
        self.reach(HandMove(arm=arm))
        earlier=arm_engine(self.body)
        earlier.submit("test",arm.compile(earlier))
        while earlier.active:
            earlier.tick(.05)
        for k,p in earlier.state.pose.transforms.items():
            observed=self.m.state.pose.transforms[k]
            self.assertLess(norm(sub(observed.position_m,p.position_m)),1e-10)
            self.assertLess(norm(sub(observed.orientation_xyzw,p.orientation_xyzw)),1e-10)

    def test_palm_orientation_fits_two_axes_and_reports_unsupported_roll(self):
        p=HandGoal(wrist=(34.,-11.))
        _,report=palm_orientation(self.left,HandGoal(),IDENTITY_Q,self.left.wrist_delta(p))
        self.assertEqual(report["status"],"REACHED")
        _,report=palm_orientation(self.left,HandGoal(),IDENTITY_Q,about(self.left.axis,80.))
        self.assertEqual(report["status"],"UNREACHED")

    def test_unseen_fingertip_fit_and_unreachable_target(self):
        seed=Random(37023)
        pose=HandGoal().finger("middle",seed.uniform(31.,42.),53.,28.,7.)
        desired=self.left.tip("middle",pose)
        _,feedback=fingertip(self.left,HandGoal(fingers=curl(.35)),"middle",desired)
        self.assertEqual(feedback["status"],"REACHED")
        _,feedback=fingertip(self.left,HandGoal(),"little",(.21,.04,.05))
        self.assertEqual(feedback["status"],"UNREACHED")

    def test_bilateral_opposition_is_a_proxy_only(self):
        for h in self.profile.hands.values():
            for digit in DIGITS:
                _,report=oppose(h,HandGoal(palm=(15.,6.),fingers=curl(.6)),digit)
                self.assertEqual(report["static_status"],"PROXY_CONTACT")
                self.assertLess(report["error_m"],.002)
                self.assertFalse(report["self_overlap"])

    def test_shape_specific_surface_distance_and_contacts(self):
        for shape in ("sphere","cylinder","box"):
            target=Primitive(shape,(0.,0.,0.),.025)
            self.assertAlmostEqual(float(target.distance((.025,0.,0.))),0.)
            self.assertLess(float(target.distance((0.,0.,0.))),0.)
            self.assertGreater(float(target.distance((.10,0.,0.))),0.)
        for shape,radius in (("cylinder",.016),("box",.019),("sphere",.031)):
            obj=fixture(self.left,shape,radius)
            _,result=object_pose(self.left,preshape(radius),obj)
            self.assertIn(result["static_status"],("STATIC_CONTACT","PROXY_OVERLAP","UNREACHED"))
            if shape=="cylinder":
                self.assertEqual(result["static_status"],"STATIC_CONTACT")
                self.assertGreaterEqual(len(result["static_contact_digits"]),2)

    def test_bounded_cancellation_and_bind_reset(self):
        move=HandMove(left=HandGoal(fingers=curl(.9)))
        target=move.compile(self.m)
        self.m.submit("test",target)
        self.m.tick(.05)
        with self.assertRaises(PermissionError):
            self.m.cancel("foreign")
        self.assertEqual(self.m.cancel("test").status,"cancelling")
        count=0
        while self.m.active and count<180:
            self.m.tick(.05)
            count+=1
        self.assertEqual(self.m.feedback.status,"cancelled")
        self.m.reset("test")
        self.assertEqual(self.m.state.pose.transforms,self.body.fk())
        with self.assertRaises(ValueError):
            self.m.submit("test",Move("raw",target.objectives[:1]))
