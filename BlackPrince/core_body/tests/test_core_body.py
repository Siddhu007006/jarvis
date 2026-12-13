import unittest

import numpy as np

from BlackPrince.core_body.profile import BREATH, CoreGoal, CoreMotor
from BlackPrince.core_body.surface import breath_offsets
from BlackPrince.hair28.dynamics import engine as hair_engine
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.ues.anatomy import load_anatomy


class CoreBodyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body = load_anatomy()

    def run_goal(self, motor, goal, **opts):
        result = motor.submit("test", goal.compile(**opts))
        self.assertEqual(result.status, "accepted", result)
        for _ in range(120):
            if not motor.active:
                break
            result = motor.tick(.033)
        self.assertEqual(result.status, "reached", result)

    def test_wire_ranges_and_unique_chest_target(self):
        goal = CoreGoal(chest_deg=(3.,1.,2.),spine_deg=(5.,2.,0.),breath=.5)
        self.assertEqual(CoreGoal.from_wire(goal.to_wire()),goal)
        batch=goal.compile(neck_deg=(5.,0.,0.),head_deg=(5.,0.,0.))
        self.assertEqual(sum(x.goal.joint=="joint.chest" for x in batch.objectives),1)
        for value in ({"breath":1.1},{"spine_deg":(13.,12.,9.)},{"left_hip_deg":(float("inf"),0.,0.)}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                CoreGoal(**value)

    def test_root_ownership_bilateral_hips_and_exact_reset(self):
        m=CoreMotor(self.body)
        bind=m.state.pose.transforms
        self.run_goal(m,CoreGoal(left_hip_deg=(11.,2.,3.)))
        staged=m.state.pose.transforms
        self.assertEqual(staged["joint.right_upper_leg"],bind["joint.right_upper_leg"])
        self.assertEqual(staged["joint.root"],bind["joint.root"])
        self.assertNotEqual(staged["joint.left_foot"],bind["joint.left_foot"])
        self.run_goal(m,CoreGoal(pelvis_deg=(3.,5.,-1.),spine_deg=(6.,1.,2.),right_hip_deg=(11.,2.,3.)),
                      head_deg=(3.,4.,-1.))
        self.assertNotEqual(m.state.pose.transforms["joint.head"],bind["joint.head"])
        self.assertNotEqual(m.state.pose.transforms["joint.right_foot"],bind["joint.right_foot"])
        self.assertEqual(m.state.pose.transforms["joint.root"],bind["joint.root"])
        m.reset("test")
        self.assertEqual(m.state.pose.transforms,bind)

    def test_breath_only_moves_supported_tissue(self):
        m=CoreMotor(self.body)
        bind=m.state.pose.transforms
        self.run_goal(m,CoreGoal(breath=.73))
        self.assertAlmostEqual(m.kinematics.anatomy.breath(m.state),.73)
        self.assertEqual(m.state.pose.transforms,bind)
        points=np.array([[.08,-.13,1.32],[-.08,-.13,1.32],[.08,-.13,1.52],[.08,-.13,1.32]])
        allocation=breath_offsets(points,[1.,1.,1.,0.])
        np.testing.assert_allclose(allocation[0],allocation[1]*[-1,1,1])
        self.assertLess(allocation[0,1],0.)
        np.testing.assert_array_equal(allocation[2:],np.zeros((2,3)))

    def test_inherited_cervical_and_hair_paths_remain_exact_without_new_goals(self):
        previous, staged = hair_engine(self.body), CoreMotor(self.body)
        objective = CervicalMove(neck_deg=(4., 3., -1.), head_deg=(8., -9., 4.)).compile()
        for motor in (previous, staged):
            self.assertEqual(motor.submit("test", objective).status, "accepted")
        steps = 0
        while previous.active or staged.active:
            self.assertLess(steps, 180)
            first, second = (motor.tick(.033) for motor in (previous, staged))
            self.assertEqual(first.status, second.status)
            one, two = (motor.rig_frame().state.pose.transforms for motor in (previous, staged))
            self.assertEqual(dict(one), {name: value for name, value in two.items() if name != BREATH})
            steps += 1
        self.assertGreater(steps, 1)
