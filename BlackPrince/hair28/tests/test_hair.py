import unittest
from dataclasses import replace

import numpy as np

from BlackPrince.hair28.dynamics import Settings, engine
from BlackPrince.hair28.review_plan import GUIDES, Step, ZERO
from BlackPrince.ues.anatomy import load_anatomy


class HairTests(unittest.TestCase):
    def setUp(self):
        self.motor=engine(load_anatomy())

    def test_input_range(self):
        for data in ({"force":2.},{"gravity":float("nan")},{"region":"unknown"},{"collision":0}):
            with self.assertRaises(ValueError):
                Settings(**data)

    def test_bind_default_is_exact_and_render_preserves_authority(self):
        m=self.motor
        bind=m.state
        for _ in range(30):
            m.tick(.023)
        self.assertEqual(m.frame.body.pose.transforms,bind.pose.transforms)
        m.settings=Settings(airflow=.9)
        for _ in range(70):
            m.tick(1./30.)
        self.assertGreater(max(m.frame.feedback["deflection_mm"].values()),4.)
        self.assertIs(m.state,bind)
        for k in set(m.state.pose.transforms)-set(m.hair.ids):
            self.assertEqual(m.frame.body.pose.transforms[k],m.state.pose.transforms[k])
        for k in m.hair.ids:
            self.assertEqual(m.frame.body.pose.transforms[k].position_m,m.state.pose.transforms[k].position_m)

    def test_variable_clock_and_fixed_length(self):
        m=self.motor
        m.settings=Settings(region="rear",airflow=1.,collision=False)
        for index in range(88):
            m.tick((.008,.013,.040,.020)[index%4])
        deviations=m.frame.feedback["deflection_mm"]
        self.assertGreater(deviations["rear"],2.)
        self.assertTrue(all(deviations[k]<1.e-7 for k in ("bangs","locks","ribbons")))
        np.testing.assert_allclose(np.linalg.norm(m.frame.points-m.frame.roots,axis=1),m.hair.length[:,0],
                                   rtol=0.,atol=1.e-8)

    def test_pressure_controls_and_discontinuity_reset(self):
        m=self.motor
        base=Settings(airflow=.8,direction=60.)
        m.settings=base
        for _ in range(100):
            m.tick(.03)
        first=m.frame.points.copy()
        m.tick(.18)
        self.assertEqual(m.frame.feedback["discontinuities"],1)
        self.assertLess(max(m.frame.feedback["deflection_mm"].values()),1.e-8)
        m.settings=replace(base,enabled=False)
        m.tick(.03)
        self.assertEqual(m.frame.body.pose.transforms,m.state.pose.transforms)
        m.settings=Settings()
        m.reset("test")
        self.assertGreater(np.linalg.norm(first-m.frame.points),.004)

    def test_movement_and_settling(self):
        m=self.motor
        m.settings=Settings()
        step=GUIDES["rapid"][0]
        m.submit("test",step.move(m.kinematics.anatomy,.40))
        peak=0.
        for _ in range(180):
            m.tick(.025)
            peak=max(peak,*m.frame.feedback["deflection_mm"].values())
        self.assertEqual(m.feedback.status,"reached")
        self.assertGreater(peak,8.)
        # Gravity and contact can keep a strand off its bind lever at a held
        # rotated pose. Settling there means the endpoint stops moving.
        held=m.frame.points.copy()
        for _ in range(20):
            m.tick(.025)
        self.assertLess(float(np.linalg.norm(m.frame.points-held,axis=1).max()),.001)
        m.submit("test",Step(ZERO,ZERO).move(m.kinematics.anatomy,.40))
        for _ in range(180):
            m.tick(.025)
        self.assertLess(max(m.frame.feedback["deflection_mm"].values()),.50)

    def test_airflow_and_gravity_act_independently(self):
        m=self.motor
        m.settings=Settings(gravity=1.75)
        for _ in range(80):
            m.tick(.027)
        gravity=m.frame.points.copy()
        self.assertGreater(max(m.frame.feedback["deflection_mm"].values()),1.5)
        m.reset("test")
        m.settings=Settings(airflow=.9,direction=45.)
        for _ in range(80):
            m.tick(.027)
        self.assertGreater(np.linalg.norm(gravity-m.frame.points),.025)

    def test_live_cervical_targets_retarget_and_stop_under_one_owner(self):
        m=self.motor
        model=m.kinematics.anatomy
        self.assertEqual(m.submit("test",Step(ZERO,(0.,20.,0.)).move(model,.42)).status,"accepted")
        m.tick(.018)
        self.assertEqual(m.submit("test",Step(ZERO,(0.,-15.,0.)).move(model,.42)).status,"accepted")
        m.cancel("test")
        for _ in range(100):
            m.tick(.020)
            if not m.active:
                break
        self.assertEqual(m.feedback.status,"cancelled")
        self.assertEqual(m.frame.feedback["body_revision"],m.state.revision)


if __name__=="__main__":
    unittest.main()
