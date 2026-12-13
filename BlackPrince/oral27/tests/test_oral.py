import unittest
from dataclasses import asdict

import numpy as np

from BlackPrince.oral27.profile import OralGoal, OralMove, engine, resolve
from BlackPrince.oral27.review_plan import CASES, compiled, plan
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import JointGoal
from BlackPrince.ues1.kinematics import Target, rotation


class OralTests(unittest.TestCase):
    def setUp(self):
        self.motor=engine(load_anatomy())
        self.model=self.motor.kinematics.anatomy

    def run_move(self,move):
        result=self.motor.submit("test",move)
        self.assertEqual(result.status,"accepted",result)
        ticks=0
        while self.motor.active:
            ticks+=1
            self.assertLess(ticks,200)
            result=self.motor.tick(1./30.)
        self.assertEqual(result.status,"reached")
        self.assertGreater(ticks,1)
        return self.model.oral_feedback(self.motor.state)

    def test_wire_rejects_unsafe_values(self):
        move=OralMove(OralGoal(opening=.3,left_corner=-.7))
        self.assertEqual(OralMove.from_wire(move.to_wire()),move)
        for raw in ({"opening":-.1},{"lateral":float("nan")},{"extension":True},{"seal":1.01}):
            with self.assertRaises(ValueError):
                OralGoal(**raw)
        with self.assertRaises(ValueError):
            OralMove.from_wire({**move.to_wire(),"unit":"degrees"})

    def test_coupling_uses_achieved_aperture(self):
        a=resolve(asdict(OralGoal(opening=.10,seal=1.,extension=.95)))
        self.assertEqual((a["extension"],a["seal"]),(0.,1.))
        b=resolve(asdict(OralGoal(opening=.8,seal=.8,extension=.65,lateral=-1.,glide=1.)))
        self.assertEqual(b["seal"],0.)
        self.assertEqual(b["extension"],.65)
        self.assertLess(abs(b["lateral"]),.25)
        self.assertLess(b["glide"],.32)
        c=resolve(asdict(OralGoal(rounding=.75,spread=.65)))
        self.assertLess(c["spread"],.25)
        self.assertLess(c["rounding"],.3)

    def test_every_guide_resolves_through_one_composable_motor(self):
        neutral=self.motor.state.pose.transforms
        for key,_,_ in CASES:
            self.motor.reset("test")
            for entry in plan(key):
                feedback=self.run_move(compiled(entry,self.model))
                for name,wanted in asdict(entry[0].goal).items():
                    self.assertAlmostEqual(feedback["requested"][name],wanted,places=6)
            if key!="head":
                self.assertEqual(self.motor.state.pose.transforms["joint.head"],neutral["joint.head"])
            else:
                self.assertNotEqual(self.motor.state.pose.transforms["joint.head"],neutral["joint.head"])
        self.motor.reset("test")
        self.assertEqual(neutral,self.motor.state.pose.transforms)
        self.assertTrue(all(abs(v)<1e-8 for v in self.model.oral_feedback(self.motor.state)["effective"].values()))

    def test_motor_rejects_unbounded_direct_carrier(self):
        move=OralMove(OralGoal()).compile()
        unsafe=Target(JointGoal("oral.jaw",rotation((-.010,0.,0.))))
        from dataclasses import replace
        result=self.motor.submit("test",replace(move,objectives=(unsafe,)))
        self.assertNotEqual(result.status,"accepted")
        self.assertFalse(self.motor.active)

    def test_shared_oral_ranges_hold_during_transition(self):
        self.run_move(OralMove(OralGoal(opening=.7,lateral=-.8,extension=.8)).compile())
        result=self.motor.submit("test", OralMove(OralGoal(opening=.2,lateral=.9,seal=1.)).compile())
        self.assertEqual(result.status,"accepted")
        values=[]
        while self.motor.active:
            self.motor.tick(.033)
            state=self.model.oral_feedback(self.motor.state)
            values.append(state["effective"]["lateral"])
            self.assertLessEqual(state["effective"]["seal"],1.)
        self.assertTrue(np.all(np.diff(values)>=-1e-6))
        self.assertGreater(len(set(values)),6)
