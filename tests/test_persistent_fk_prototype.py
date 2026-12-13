import math
from pathlib import Path
import unittest

from BlackPrince.ues.anatomy import load_anatomy
from benchmarks.native_fk.persistent import PersistentFK

DLL = Path(__file__).resolve().parents[1] / "benchmarks/native_fk/build-persistent/persistent.dll"


@unittest.skipUnless(DLL.is_file(), "optional persistent native prototype has not been built")
class PersistentFKTests(unittest.TestCase):
    def test_varied_frames_match_python_and_reset(self):
        anatomy = load_anatomy()
        selected = sorted(anatomy.preview)
        with PersistentFK(anatomy, DLL) as native:
            buffers = (id(native.batch_indices), id(native.batch_deltas))
            for frame in range(24):
                angle = .09 * math.sin(frame*.3)
                rotations = {name: (math.sin(angle/2), 0., 0., math.cos(angle/2))
                             for name in selected[frame % 3::3]}
                actual, expected = native.forward(rotations), anatomy.fk(rotations)
                for name in actual:
                    for a, b in zip(actual[name].position_m + actual[name].orientation_xyzw,
                                    expected[name].position_m + expected[name].orientation_xyzw):
                        self.assertAlmostEqual(a, b, places=12)
            self.assertEqual(buffers, (id(native.batch_indices), id(native.batch_deltas)))
            actual, expected = native.forward({}), anatomy.fk({})
            for name in actual:
                for a, b in zip(actual[name].position_m + actual[name].orientation_xyzw,
                                expected[name].position_m + expected[name].orientation_xyzw):
                    self.assertAlmostEqual(a, b, places=12)
        native.close()
        with self.assertRaises(RuntimeError):
            native.forward({})

    def test_invalid_batch_does_not_replace_last_pose(self):
        anatomy = load_anatomy()
        joint = next(iter(anatomy.preview))
        with PersistentFK(anatomy, DLL) as native:
            before = native.forward({joint: (0., 0., 0., 1.)})
            with self.assertRaises(ValueError):
                native.forward({joint: (0., 0., 0., 0.)})
            after = native.pose(native.handle)
            self.assertEqual(tuple(after[i] for i in range(7)),
                             before[native.names[0]].position_m + before[native.names[0]].orientation_xyzw)
            with self.assertRaises(ValueError):
                native.forward({"unknown": (0., 0., 0., 1.)})
