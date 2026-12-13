from random import Random
import unittest

from BlackPrince.eye25.profile import EYES, EyeGoal, OcularMove
from BlackPrince.face26.profile import GROUPS, LABELS, FaceMove, FaceSide, engine
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues1.kinematics import rotation, Target
from BlackPrince.ues.motor import JointGoal


class FaceTests(unittest.TestCase):
    def setUp(self):
        self.motor=engine(load_anatomy())
        self.a=self.motor.kinematics.anatomy

    def run_move(self,move):
        self.assertEqual(self.motor.submit("verify",move).status,"accepted")
        rows=[]
        for _ in range(180):
            if not self.motor.active:
                self.assertEqual(self.motor.feedback.status,"reached")
                return rows
            self.motor.tick(.025)
            rows.append(self.a.facial_feedback(self.motor.state))
        self.fail("The move did not settle")

    def test_wired_type_and_invalid_value(self):
        m=FaceMove(FaceSide(inner_raise=.7),FaceSide(cheek_raise=.2))
        self.assertEqual(FaceMove.from_wire(m.to_wire()),m)
        with self.assertRaises(ValueError):
            FaceSide(brow_draw=1.1)
        with self.assertRaises(ValueError):
            FaceSide(orbital_tighten=float("nan"))

    def test_each_activation_is_independent_and_continuous(self):
        for side in ("left","right"):
            for name in LABELS:
                self.motor.reset("verify")
                m=FaceMove(**{side:FaceSide(**{name:1.})})
                rows=self.run_move(m.compile())
                values=[r["effective"][side][name] for r in rows]
                self.assertGreater(len(set(values)),5)
                self.assertAlmostEqual(values[-1],1.)
                self.assertTrue(all(a<=b+1e-9 for a,b in zip(values,values[1:])))
                self.assertTrue(all(not any(r["effective"]["right" if side=="left" else "left"].values()) for r in rows))
                self.assertEqual(self.motor.state.pose.transforms,self.a.bind)

    def test_seeded_combinations_stay_bounded_and_exact_reset(self):
        rng=Random(260134)
        for _ in range(8):
            move=FaceMove(*(FaceSide(**{n:rng.uniform(0.,1.) for n in LABELS}) for _ in range(2)))
            rows=self.run_move(move.compile())
            for sample in rows:
                for values in sample["effective"].values():
                    self.assertLessEqual(values["cheek_raise"]+values["orbital_tighten"],1.+1e-9)
                    self.assertLessEqual(values["cheek_compress"]+values["cheek_lateral"],1.+1e-9)
                    self.assertTrue(all(0.<=x<=1. for x in values.values()))
        self.motor.reset("verify")
        self.assertEqual(self.motor.state.pose.transforms,self.a.bind)
        self.assertTrue(all(not any(v.values()) for v in self.a.facial_feedback(self.motor.state)["effective"].values()))

    def test_one_snapshot_contains_gaze_lid_and_cervical(self):
        eye=OcularMove(left=EyeGoal(4.,-2.,.5),right=EyeGoal(4.,-2.,.15))
        neck=CervicalMove((6.,-4.,1.),(12.,6.,2.))
        move=FaceMove(FaceSide(cheek_raise=.7),FaceSide(nose_wrinkle=.75))
        self.run_move(move.compile(eye.compile(self.a,neck.compile().objectives).objectives))
        self.assertEqual(self.a.facial_feedback(self.motor.state)["revision"],self.motor.state.revision)
        self.assertGreater(self.a.feedback(self.motor.state)["sides"]["left"]["closure"],.50)
        self.assertNotEqual(self.motor.state.pose.transforms["joint.head"],self.a.bind["joint.head"])
        self.assertNotEqual(self.motor.state.pose.transforms[EYES[0]],self.a.bind[EYES[0]])

    def test_motor_checks_raw_carriers(self):
        item=Target(JointGoal(next(iter(GROUPS)),rotation((-.015,0.,0.))))
        outcome=self.motor.submit("verify",FaceMove().compile((item,)))
        self.assertEqual(outcome.status,"limited")


if __name__=="__main__":
    unittest.main()
