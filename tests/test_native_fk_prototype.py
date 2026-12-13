"""Tests for the optional, isolated native FK experiment."""
import ctypes
from pathlib import Path
import unittest

from benchmarks.native_fk.compare import compare, load_native


DLL = Path(__file__).resolve().parents[1] / "benchmarks/native_fk/build/fk.dll"


@unittest.skipUnless(DLL.is_file(), "optional native FK prototype has not been built")
class NativeFKPrototypeTests(unittest.TestCase):
    def test_canonical_skeleton_and_varied_poses_match_python(self):
        result = compare(DLL, repeats=2)
        self.assertEqual(result["segments"], 166)
        self.assertEqual(result["distinct_poses"], 12)
        self.assertLessEqual(result["max_component_abs_error"], 1e-12)

    def test_malformed_transforms_and_topology_are_rejected(self):
        library, fn = load_native(DLL)
        parent = (ctypes.c_int * 1)(-1)
        output = (ctypes.c_double * 7)()
        local = (ctypes.c_double * 7)(0, 0, 0, 0, 0, 0, 1)
        self.assertEqual(fn(parent, local, output, 1), 0)
        local[0] = float("nan")
        self.assertNotEqual(fn(parent, local, output, 1), 0)
        local[0], local[6] = 0., 0.
        self.assertNotEqual(fn(parent, local, output, 1), 0)
        local[6], parent[0] = 1., 0
        self.assertNotEqual(fn(parent, local, output, 1), 0)
        self.assertIsNotNone(library)
