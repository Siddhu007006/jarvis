from pathlib import Path
import unittest

from benchmarks.native_fk.physical_shadow import run
from BlackPrince.shoulder21.profile import ShoulderAnatomy, ShoulderGoal, key
from BlackPrince.ues.anatomy import load_anatomy
from math import dist

DLL = Path(__file__).resolve().parents[1] / "benchmarks/native_fk/build-persistent/persistent.dll"


@unittest.skipUnless(DLL.is_file(), "optional native FK prototype has not been built")
class NativePhysicalShadowTests(unittest.TestCase):
    def test_solved_motor_pose_reconstruction_and_chart_mismatch(self):
        result = run(DLL, frames=3)
        self.assertEqual(result["segments"], 166)
        self.assertLess(result["physical_position_max_m"], 1e-12)
        self.assertLess(result["physical_quaternion_max_l2_sign_invariant"], 1e-12)
        self.assertGreater(result["direct_chart_as_rotation_max_m"], .1)

    def test_shoulder_chart_is_not_a_canonical_local_rotation(self):
        anatomy = load_anatomy()
        shoulder = ShoulderAnatomy(anatomy)
        arm, clavicle = ShoulderGoal(elevation_deg=26.5, plane_deg=28.).encode()
        charts = {key("left", "upper_arm"): arm, key("left", "shoulder"): clavicle}
        self.assertNotIn(key("left", "shoulder"), anatomy.preview)
        naive = anatomy.fk({name: value for name, value in charts.items() if name in anatomy.preview})
        physical = shoulder.fk(charts)
        self.assertGreater(dist(naive["joint.left_hand"].position_m,
                                physical["joint.left_hand"].position_m), .5)
