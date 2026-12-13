import unittest
from math import radians

import numpy as np
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues1.motion import ContinuousMotor
from BlackPrince.ues2.anatomical import AnatomicalMove, feedback, requested, sweep, templates
from BlackPrince.ues2.deformation import Corrective, Surface, corrective_outputs, mirrored_displacement, paired_surface_gaps


class Profiles(unittest.TestCase):
    def setUp(self):
        self.anatomy=load_anatomy()
        self.motor=ContinuousMotor(self.anatomy)
        self.profiles=templates(self.anatomy)

    def move(self,p,values):
        result=self.motor.submit("review",requested(p,values).compile(self.motor,self.profiles))
        self.assertEqual(result.status,"accepted")
        rows=[]
        for i in range(300):
            result=self.motor.tick(.024)
            rows.append(feedback(p,self.motor.state)["angles"])
            if not self.motor.active:
                break
        self.assertEqual(result.status,"reached")
        return rows

    def test_all_profiles_generated_sweeps_preserve_continuous_constraints(self):
        for p in self.profiles.values():
            for values in sweep(p,tuple(p.axes)):
                samples=self.move(p,values)
                self.assertGreater(len(samples),1)
                for key,target in values.items():
                    self.assertAlmostEqual(samples[-1][key],target,places=7)
            for key,bind in self.anatomy.fk().items():
                actual=self.motor.state.pose.transforms[key]
                np.testing.assert_allclose(actual.position_m,bind.position_m,rtol=0,atol=1e-12)
                np.testing.assert_allclose(actual.orientation_xyzw,bind.orientation_xyzw,rtol=0,atol=1e-12)
            self.motor.reset("review")

    def test_passive_values_and_dependent_range_are_rejected(self):
        p=self.profiles["left_wrist"]
        for values in ({"flexion":radians(5),"deviation":0.},{"flexion":radians(3),"deviation":radians(3)}):
            with self.assertRaises(ValueError):
                requested(p,values).compile(self.motor,self.profiles)
        self.assertAlmostEqual(p.remaining("flexion",{"flexion":0.,"deviation":radians(3)})[1],radians(2))
        self.assertAlmostEqual(p.axes["flexion"].passive_rad[1],radians(6))

    def test_coupling_rejects_an_independent_reference_pose(self):
        from BlackPrince.ues.motor import JointGoal
        from BlackPrince.ues1.motion import Move
        from BlackPrince.ues1.kinematics import Target,rotation
        p=self.profiles["cervical"]
        original=Move("outside",(Target(JointGoal("joint.head",rotation((radians(2),0.,0.)))),))
        self.motor.submit("review",original)
        while self.motor.active:
            self.motor.tick(.05)
        with self.assertRaisesRegex(ValueError,"outside the coordinate profile"):
            requested(p,p.neutral).compile(self.motor,self.profiles)

    def test_combined_symmetry_on_real_bind(self):
        targets=tuple((label,(("flexion",radians(3)),("deviation",radians(1))))
                      for label in ("left_wrist","right_wrist"))
        move=AnatomicalMove("mirror",targets).compile(self.motor,self.profiles)
        self.motor.submit("review",move)
        while self.motor.active:
            self.motor.tick(.05)
        start=self.anatomy.fk()
        end=self.motor.state.pose.transforms
        keys=["joint.left_index_proximal","joint.right_index_proximal"]
        coordinates=[np.array(end[k].position_m)-start[k].position_m for k in keys]
        self.assertLess(mirrored_displacement(coordinates[0],coordinates[1]),2e-6)

    def test_rejects_unsupported_wire_conflicts_and_active_request(self):
        wire={"schema":"mk37.ues2.anatomical_move/1","command_id":"proof","angular_unit":"rad",
              "targets":{"left_ankle":{"dorsiflexion":.02}},"speed":1.}
        request=AnatomicalMove.from_wire(wire)
        move=request.compile(self.motor,self.profiles)
        self.assertAlmostEqual(move.speed,1.25/3.)
        self.motor.submit("review",move)
        with self.assertRaisesRegex(ValueError,"at rest"):
            request.compile(self.motor,self.profiles)
        wire["angular_unit"]="deg"
        with self.assertRaises(ValueError):
            AnatomicalMove.from_wire(wire)
        other=AnatomicalMove("x",(("shoulder",(("abduction",0.),)),))
        with self.assertRaisesRegex(ValueError,"Unsupported"):
            other.compile(ContinuousMotor(self.anatomy),self.profiles)


class Deformation(unittest.TestCase):
    def test_smooth_bounded_pose_rule_and_reset(self):
        rule=Corrective("wrist","flexion","compression","surface",.01,.05,.6)
        other=Corrective("wrist","flexion","stretch","surface",.01,-.05,.6)
        self.assertEqual(corrective_outputs((rule,other),{}),{"surface":0.})
        self.assertAlmostEqual(corrective_outputs((rule,other),{"wrist":{"flexion":.03}})["surface"],.3)
        self.assertEqual(corrective_outputs((rule,other),{"wrist":{"flexion":-.08}})["surface"],.6)

    def test_closed_volume_open_surface_and_split_seam(self):
        v=np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1]],dtype=float)
        faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]]
        m=Surface(v,faces).compare(v*2)
        self.assertTrue(m["oriented_closed_surface"])
        self.assertAlmostEqual(m["signed_enclosed_volume_change_ratio"],7.)
        o=Surface(v,faces[:-1]).compare(v*2)
        self.assertEqual(o["open_boundary_edges"],3)
        self.assertIsNone(o["signed_enclosed_volume_change_ratio"])
        self.assertAlmostEqual(paired_surface_gaps(v,v*2,[(0,1)])["max_added_gap_m"],1.)
        silhouettes=Surface(v,faces)
        self.assertEqual(silhouettes.silhouettes(v)["views"]["front_xz"]["iou"],1.)
        self.assertLess(silhouettes.silhouettes(v+np.array([.3,0.,0.]))["views"]["front_xz"]["iou"],1.)


if __name__=="__main__":
    unittest.main()
