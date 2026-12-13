import unittest

import numpy as np

from BlackPrince.face26.profile import LABELS, engine
from BlackPrince.face26r1.ranges import CASES,LEVELS,MAXIMA_MM,calibrate_delta,guide
from BlackPrince.ues.anatomy import load_anatomy


class RangeContractTests(unittest.TestCase):
    def test_calibration_retains_direction_and_neutral_support(self):
        self.assertEqual(set(LABELS),set(MAXIMA_MM))
        self.assertGreater(len(set(MAXIMA_MM.values())),6)
        source=np.array([[0.,0.,0.],[.001,-.001,.002]])
        for target in MAXIMA_MM.values():
            field=calibrate_delta(source,target)
            self.assertTrue(np.all(field[0]==0))
            self.assertAlmostEqual(1000.*np.linalg.norm(field[1]),target)
            self.assertTrue(np.allclose(np.cross(field[1],source[1]),0.))
        with self.assertRaises(ValueError):
            calibrate_delta(np.zeros_like(source),1.)

    def test_each_focus_channel_reaches_selected_peak_for_each_side(self):
        for side in ("left","right"):
            for name in LABELS:
                moves=guide("brow_raise",.43,.83,side,channel=name)
                for i,(move,eyes,head,hold) in enumerate(moves):
                    self.assertAlmostEqual(getattr(getattr(move,side),name),.83*LEVELS[i])
                    opposite=move.right if side=="left" else move.left
                    self.assertTrue(all(getattr(opposite,field)==0. for field in LABELS))
                    self.assertIsNone(eyes)
                    self.assertIsNone(head)
                    self.assertEqual(hold,i==len(LEVELS)-1)

    def test_guides_reach_without_returning_to_neutral(self):
        motor=engine(load_anatomy())
        model=motor.kinematics.anatomy
        for case,_,_ in CASES:
            motor.reset("unit")
            rows=guide(case,.50,1.)
            for face,eye,neck,_ in rows:
                extras=() if neck is None else neck.compile().objectives
                if eye is not None:
                    extras=eye.compile(model,extras).objectives
                self.assertEqual(motor.submit("unit",face.compile(extras)).status,"accepted")
                while motor.active:
                    motor.tick(.04)
                self.assertEqual(motor.feedback.status,"reached")
            effective=model.facial_feedback(motor.state)["effective"]
            self.assertGreater(max(x for side in effective.values() for x in side.values()),.4)
            self.assertTrue(rows[-1][3])


if __name__=="__main__":
    unittest.main()
