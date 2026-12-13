from math import acos,degrees
from random import Random
import unittest

from BlackPrince.ues.anatomy import dot, load_anatomy, rotate
from BlackPrince.shoulder21.profile import ShoulderGoal, ShoulderMove, engine, key


class TestShoulder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model=load_anatomy()

    def test_roundtrip_versioned_input(self):
        request=ShoulderMove(ShoulderGoal(142.,36.,14.,4.,-3.,-6.),ShoulderGoal(105.,0.,-28.))
        self.assertEqual(request,ShoulderMove.from_wire(request.to_wire()))
        wire=request.to_wire()
        wire["angle_unit"]="rad"
        with self.assertRaises(ValueError):
            ShoulderMove.from_wire(wire)

    def test_refuses_beyond_posterior_or_axial_limit_and_nonfinite(self):
        for args in [(175.,90.,0.),(148.,112.,0.),(160.,50.,25.),(60.,-13.,0.),
                     (float("nan"),90.,0.),(True,90.,0.)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                ShoulderGoal(*args)

    def test_encode_decode_with_endpoint_tolerance(self):
        for a in (ShoulderGoal(25.,120.,30.,7.,9.,8.),ShoulderGoal(160.,-12.,-16.,-7.,-9.,-8.)):
            b=ShoulderGoal.decode(*a.encode())
            for field in a.__dataclass_fields__:
                self.assertAlmostEqual(getattr(a,field),getattr(b,field),places=8)

    def test_bind_identical_and_untouched_chain_stays_neutral(self):
        m=engine(self.model)
        self.assertEqual(self.model.fk(),m.state.pose.transforms)
        feedback=m.submit("tester",ShoulderMove(ShoulderGoal(128.,42.,15.)).compile(m))
        self.assertEqual("accepted",feedback.status)
        while m.active:
            last=m.tick(.04)
        self.assertEqual("reached",last.status)
        for k in ("joint.right_upper_arm","joint.right_foot","joint.head","joint.chest"):
            self.assertEqual(self.model.fk()[k],m.state.pose.transforms[k])
        m.reset("tester")
        self.assertEqual(self.model.fk(),m.state.pose.transforms)

    def test_girdle_coupling_varies_with_pose_and_direction(self):
        profile=engine(self.model).kinematics.anatomy
        x=profile.build_shoulder("left",ShoulderGoal(100.,90.))[-1]
        y=profile.build_shoulder("left",ShoulderGoal(130.,90.))[-1]
        z=profile.build_shoulder("left",ShoulderGoal(160.,90.))[-1]
        front=profile.build_shoulder("left",ShoulderGoal(160.,0.))[-1]
        self.assertGreater(z,y)
        self.assertGreater(y,x)
        self.assertNotAlmostEqual(z-y,y-x,places=2)
        self.assertLess(front,z)

    def test_held_out_bilateral_objectives_and_continuous_envelope(self):
        m=engine(self.model)
        rng=Random(376021)
        n=0
        for _ in range(10):
            a,b=(ShoulderGoal(rng.uniform(25,160),rng.uniform(-9,90),rng.uniform(-15,15),
                              rng.uniform(-3,3),rng.uniform(-5,5),rng.uniform(-4,4)) for _ in range(2))
            feedback=m.submit("tester",ShoulderMove(a,b,.32).compile(m))
            self.assertEqual("accepted",feedback.status)
            while m.active:
                last=m.tick(.05)
                n+=1
                for side in ("left","right"):
                    anatomical=m.kinematics.anatomy.decode(side,m.state)
                    segment=key(side,"upper_arm")
                    pose=m.state.pose.transforms[segment]
                    vec=rotate(pose.orientation_xyzw,(0.,1.,0.))
                    angle=degrees(acos(max(-1.,min(1.,dot(vec,(0.,0.,-1.))))))
                    self.assertAlmostEqual(anatomical.elevation_deg,angle,delta=.002)
                    local=self.model.segments[segment].rest.position_m
                    self.assertEqual(m.state.pose.transforms[key(side,"shoulder")].point(local),pose.position_m)
            self.assertEqual("reached",last.status)
        self.assertGreater(n,120)

    def test_no_bypass_for_live_retarget_no_side_or_invalid_speed(self):
        m=engine(self.model)
        for request in (ShoulderMove(),ShoulderMove(ShoulderGoal(),speed=.4)):
            with self.assertRaises(ValueError):
                request.compile(m)
        move=ShoulderMove(ShoulderGoal(155.,90.,10.))
        self.assertEqual(m.submit("tester",move.compile(m)).status,"accepted")
        with self.assertRaises(ValueError):
            move.compile(m)
