import unittest

from BlackPrince.face26.profile import LABELS,engine
from BlackPrince.face26r1.ranges import guide
from BlackPrince.face26r2.review_plan import CASES,LEVELS,plan
from BlackPrince.ues.anatomy import load_anatomy


class ReconstructionGuideTests(unittest.TestCase):
    def test_independent_focus_and_four_levels(self):
        for name in LABELS:
            for side in ("left","right"):
                targets=plan("cheek_raise",.50,1.,side,name)
                self.assertEqual(tuple(getattr(getattr(t[0],side),name) for t in targets),LEVELS)
                self.assertTrue(all(getattr(t[0],"left" if side=="right" else "right")==type(t[0].left)()
                                    for t in targets))
                self.assertTrue(targets[-1][-1])

    def test_original_defect_target_is_exact_at_full_intensity(self):
        reference=guide("ocular",.50,1.)[-1]
        rebuilt=plan("ocular",.50,1.,"both")[-1]
        self.assertEqual(rebuilt[:3],reference[:3])
        self.assertEqual((rebuilt[1].left.closure,rebuilt[1].right.closure),(.68,.28))

    def test_independent_closure_retains_opposite_neutral(self):
        for side in ("left","right"):
            targets=plan("lids",.50,1.,side)
            self.assertEqual(tuple(getattr(t[1],side).closure for t in targets),LEVELS)
            self.assertEqual(tuple(getattr(t[1],"left" if side=="right" else "right").closure
                                   for t in targets),(0.,0.,0.,0.))

    def test_each_guide_runs_through_unchanged_motor(self):
        motor=engine(load_anatomy())
        for case,_,_ in CASES:
            motor.reset("test")
            for move,eye,head,_ in plan(case,.50,1.,"both"):
                extras=() if head is None else head.compile().objectives
                if eye:
                    extras=eye.compile(motor.kinematics.anatomy,extras).objectives
                self.assertEqual(motor.submit("test",move.compile(extras)).status,"accepted")
                ticks=0
                while motor.active and ticks<170:
                    motor.tick(.04)
                    ticks+=1
                self.assertEqual(motor.feedback.status,"reached")


if __name__=="__main__":
    unittest.main()
