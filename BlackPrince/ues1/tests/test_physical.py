"""Deterministic, generated kinematics and execution checks."""
import unittest
from math import radians

import numpy as np

from BlackPrince.ues.anatomy import IDENTITY_Q, inverse, load_anatomy, multiply, rotate, sub
from BlackPrince.ues.motor import FrameGoal, JointGoal
from BlackPrince.ues1.kinematics import Contact, Plane, Probe, Separation, Target, rotation
from BlackPrince.ues1.motion import (
    BASE_ACCEL_RAD_S2, BASE_SPEED_RAD_S, CLEARANCE_TOL_M, ContinuousMotor, Move,
)

LEFT = "joint.left_hand"
RIGHT = "joint.right_hand"
FOOT = "joint.right_foot"
HEAD = "joint.head"
ARM = "joint.left_upper_arm"
POINT = (0., .06, 0.)


def local(joint, x, y=0., z=0.):
    return Target(JointGoal(joint, rotation(tuple(radians(a) for a in (x, y, z)))))


def advance(motor):
    for _ in range(501):
        result = motor.tick(.02)
        if result.status in ("reached", "paused", "cancelled", "failed"):
            return result
    raise AssertionError("Trajectory did not terminate")


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body = load_anatomy()

    def setUp(self):
        self.motor = ContinuousMotor(self.body)
        self.kin = self.motor.kinematics

    def test_mixed_simultaneous_unseen_position_and_orientation(self):
        for shift in (1., -2.1, 3.4):
            candidate = self.kin.bind()
            for key, xyz in {ARM:(shift, 1.2, -2.), LEFT:(2., -1., 1.5), FOOT:(2.5, 1.1, -2.),
                             "joint.right_upper_leg": (1.3, -.6, shift), HEAD:(-.7, 3., -shift)}.items():
                candidate[self.kin.indices[key]] = np.radians(xyz)
            poses = self.kin.forward(candidate)
            goals = tuple(Target(FrameGoal(key, poses[key].point(POINT), poses[key].orientation_xyzw, POINT),
                                 (parent,key))
                          for key,parent in ((LEFT,ARM),(FOOT,"joint.right_upper_leg")))
            goals += (local(HEAD,-.7,3.,-shift),)
            self.assertEqual(self.motor.submit("owner",Move("mixed",goals)).status,"accepted")
            result = advance(self.motor)
            self.assertEqual(result.status,"reached")
            self.assertTrue(all(x.reached for x in result.residuals))
            self.assertEqual(self.motor.state.joints["joint.left_foot"].orientation_xyzw,IDENTITY_Q)

    def test_relative_frame_with_moving_reference(self):
        candidate = self.kin.bind()
        candidate[self.kin.indices[HEAD]] = np.radians((3.,0.,0.))
        candidate[self.kin.indices["joint.chest"]] = np.radians((0.,3.,0.))
        poses = self.kin.forward(candidate)
        ref = poses["joint.chest"]
        desired = multiply(inverse(ref.orientation_xyzw),poses[HEAD].orientation_xyzw)
        offset = rotate(inverse(ref.orientation_xyzw),sub(poses[HEAD].point(POINT),ref.position_m))
        target = Target(FrameGoal(HEAD,offset,desired,POINT),(HEAD,),"joint.chest")
        self.assertEqual(self.motor.submit("owner",Move("relative",(target,local("joint.chest",0.,3.)))).status,"accepted")
        self.assertTrue(all(r.reached for r in advance(self.motor).residuals))

    def test_prefer_a_valid_joint_configuration(self):
        pose = self.kin.bind()
        pose[self.kin.indices[ARM]] = np.radians((2.,0.,0.))
        pose[self.kin.indices[LEFT]] = np.radians((2.,0.,0.))
        goal = self.kin.forward(pose)[LEFT].orientation_xyzw
        target = Target(FrameGoal(LEFT,orientation_xyzw=goal),(ARM,LEFT))
        preferred = (local(LEFT,5.).goal,local(ARM,-1.).goal)
        self.assertEqual(self.motor.submit("owner",Move("preferred",(target,),preferred=preferred)).status,"accepted")
        self.assertEqual(advance(self.motor).status,"reached")

    def test_bounds_smoothness_and_speed(self):
        durations = []
        for speed in (.4, 1.2):
            self.motor.submit("owner", Move("speed",(local(HEAD,5.,-2.,3.),),speed))
            active = self.motor._active
            durations.append(active.curve.seconds)
            for t in np.linspace(0,active.curve.seconds,201):
                pos,vel,acc = active.curve.sample(t)
                self.assertLessEqual(np.max(np.abs(pos)),radians(6)+1e-9)
                self.assertLessEqual(np.max(np.linalg.norm(vel,axis=1)),BASE_SPEED_RAD_S*speed+1e-9)
                self.assertLessEqual(np.max(np.linalg.norm(acc,axis=1)),BASE_ACCEL_RAD_S2*speed+1e-9)
            self.assertEqual(advance(self.motor).status,"reached")
            self.assertFalse(np.any(self.motor._velocity))
            self.assertFalse(np.any(self.motor._acceleration))
            self.motor.reset("owner")
        self.assertGreater(durations[0],durations[1])

    def test_retarget_c2_and_rollback_of_unreachable_update(self):
        self.motor.submit("owner",Move("initial",(local(HEAD,4.),)))
        for _ in range(6):
            self.motor.tick(.02)
        before = (self.motor._pose.copy(),self.motor._velocity.copy(),self.motor._acceleration.copy())
        outcome = self.motor.submit("owner",Move("update",(local(HEAD,-3.,2.),local(FOOT,1.))))
        self.assertEqual(outcome.status,"accepted",outcome.reason)
        for a,b in zip(before,self.motor._active.curve.sample(0)):
            np.testing.assert_allclose(a,b,atol=1e-12)
        old = self.motor._active
        rev = self.motor.state.revision
        self.assertEqual(self.motor.submit("owner",Move("impossible",(Target(FrameGoal(LEFT,(4.,0.,0.))),))).status,
                         "unreachable")
        self.assertIs(self.motor._active,old)
        self.assertEqual(self.motor.state.revision,rev)
        self.assertEqual(advance(self.motor).command_id,"update")

    def test_pause_resume_cancel_and_bind_reset(self):
        self.motor.submit("owner", Move("hold",(local(FOOT,5.),local(HEAD,-4.))))
        self.motor.tick(.05)
        self.assertEqual(self.motor.pause("owner").status,"pausing")
        self.assertEqual(advance(self.motor).status,"paused")
        revision = self.motor.state.revision
        self.assertEqual(self.motor.tick(.4).pose_revision,revision)
        self.assertEqual(self.motor.resume("owner").status,"accepted")
        self.motor.tick(.04)
        self.assertEqual(self.motor.cancel("owner").status,"cancelling")
        self.assertEqual(advance(self.motor).status,"cancelled")
        revision = self.motor.state.revision
        self.assertEqual(self.motor.tick(1.).pose_revision,revision)
        self.assertEqual(self.motor.reset("owner").status,"idle")
        self.assertEqual(self.motor.state.pose.transforms,self.body.fk())

    def test_conflicting_owner_unsupported_and_limits(self):
        self.motor.submit("one",Move("id",(local(HEAD,4.),)))
        for operation in (self.motor.cancel,self.motor.pause,self.motor.reset):
            with self.assertRaises(PermissionError):
                operation("two")
        with self.assertRaises(PermissionError):
            self.motor.submit("two",Move("another",(local(FOOT,4.),)))
        with self.assertRaises(ValueError):
            self.motor.submit("one",Move("unknown",(local("not.canonical",3.),)))
        with self.assertRaises(ValueError):
            self.motor.submit("one",Move("duplicate",(local(HEAD,3.),local(HEAD,1.))))
        self.assertEqual(self.motor.submit("one",Move("limit",(local(HEAD,7.),))).status,"limited")
        self.assertEqual(advance(self.motor).command_id,"id")

    def test_probe_contacts_a_plane_along_generated_path(self):
        state = self.kin.bind()
        state[self.kin.indices[ARM]] = np.radians((0.,0.,-3.))
        probe = Probe(LEFT,POINT)
        point = probe.position(self.kin.forward(state))
        initial = probe.position(self.motor.state.pose.transforms)
        axis = max(range(3),key=lambda k:abs(initial[k]-point[k]))
        normal = tuple(float(k==axis)*(1 if initial[axis]>point[axis] else -1) for k in range(3))
        plane = Plane(probe,normal,point[axis]*normal[axis],"test surface")
        got = self.motor.submit("owner",Move("contact",(Contact(plane,point,(ARM,LEFT)),)))
        self.assertEqual(got.status,"accepted",got.reason)
        end = advance(self.motor)
        self.assertEqual(end.status,"reached")
        self.assertLessEqual(abs(end.clearance_m[0][1]),CLEARANCE_TOL_M)

    def test_environment_and_self_separation_block_before_any_motion(self):
        p = Probe(LEFT,POINT)
        state = self.kin.bind()
        state[self.kin.indices[ARM]] = np.radians((0.,0.,-5.))
        end = p.position(self.kin.forward(state))
        pose = self.motor.state.pose.transforms
        begin = p.position(pose)
        axis = max(range(3),key=lambda k:abs(end[k]-begin[k]))
        normal = tuple(float(k==axis)*(1 if begin[axis]>end[axis] else -1) for k in range(3))
        plane = Plane(p,normal,(end[axis]+begin[axis])/2*normal[axis])
        result = self.motor.submit("owner",Move("obstacle",(local(ARM,0.,0.,-5.),),constraints=(plane,)))
        self.assertEqual(result.status,"unreachable")
        self.assertIn("blocked by",result.reason)
        gap = np.linalg.norm(np.array(begin)-Probe(HEAD).position(pose))
        violation = Separation(p,Probe(HEAD),float(gap)+.002)
        result = self.motor.submit("owner",Move("overlap",(local(HEAD,4.),),constraints=(violation,)))
        self.assertEqual(result.status,"unreachable")
        self.assertIn("self separation",result.reason)
        self.assertEqual(self.motor.state.revision,0)

    def test_swept_interior_violation_with_clear_endpoints(self):
        # A near tangent plane: endpoints are clear because the probe follows an arc.
        p = Probe(LEFT,POINT)
        pivot = self.motor.state.pose.transforms[ARM].position_m
        initial = p.position(self.motor.state.pose.transforms)
        line = np.array(initial)-pivot
        # ARM local Z axis in rig space.
        axis = np.array(rotate(self.motor.state.pose.transforms[ARM].orientation_xyzw,(0.,0.,1.)))
        line -= np.dot(line,axis)*axis
        unit = line/np.linalg.norm(line)
        normal = tuple(map(float,-unit))
        def get_pose(deg):
            trial = self.kin.bind()
            trial[self.kin.indices[ARM],2]=radians(deg)
            return p.position(self.kin.forward(trial))
        endpoints = [np.dot(normal,get_pose(deg)) for deg in (-6.,6.)]
        mid = np.dot(normal,initial)
        self.assertGreater(min(endpoints)-mid,.0006)
        self.motor.submit("owner",Move("start",(local(ARM,0.,0.,-6.),)))
        advance(self.motor)
        plane = Plane(p,normal,float((mid+min(endpoints))*.5))
        result = self.motor.submit("owner",Move("crossing",(local(ARM,0.,0.,6.),),constraints=(plane,)))
        self.assertEqual(result.status,"unreachable")
        self.assertIn("inside path",result.reason)

    def test_repeated_execution_and_bounded_stall(self):
        values = []
        for _ in range(3):
            self.motor.submit("owner",Move("repeat",(local(HEAD,3.),local(FOOT,-4.))))
            self.motor.tick(30.)
            self.assertAlmostEqual(self.motor._active.elapsed,.05)
            advance(self.motor)
            values.append(self.motor.state.pose.transforms)
            self.motor.reset("owner")
        self.assertEqual(values[0],values[1])
        self.assertEqual(values[1],values[2])


if __name__ == "__main__":
    unittest.main()
