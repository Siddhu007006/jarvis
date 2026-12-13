import ctypes
import unittest
from unittest.mock import patch

from benchmarks.black_prince_live import cadence_by_pressure, dominant_graphics_adapter, sampled_adapter
from benchmarks.dxgi_memory import DxgiMemory, _MemoryInfo


class DxgiMemoryTests(unittest.TestCase):
    def test_cadence_omits_transition_intervals_and_adapter_requires_real_hardware(self):
        split = cadence_by_pressure([(0., "moderate"), (.08, "moderate"), (.26, "high"), (.385, "high")])
        self.assertEqual(split["moderate"]["median"], 80.)
        self.assertEqual(split["high"]["median"], 125.)
        hardware = {"index": 2, "software": False}
        sample = {"adapters": [hardware, {"index": 3, "software": True}]}
        self.assertIs(sampled_adapter(sample, 2), hardware)
        self.assertIsNone(sampled_adapter(sample, 3))

    def test_small_integrated_allocation_does_not_override_discrete_rendering_evidence(self):
        active = {"adapters": [
            {"luid": "amd", "software": False, "local": {"usage_bytes": 8}},
            {"luid": "rtx", "software": False, "local": {"usage_bytes": 73}, "non_local": {"usage_bytes": 5}},
            {"luid": "software", "software": True, "local": {"usage_bytes": 100}},
        ]}
        self.assertEqual(dominant_graphics_adapter({"adapters": []}, active), "rtx")

    def test_sample_keeps_segment_usage_and_errors_separate_and_releases_once(self):
        memory = DxgiMemory.__new__(DxgiMemory)
        memory._adapters = [(123, {"adapter": "Test adapter"})]
        memory.error = None

        def query(adapter, node, segment, target):
            self.assertEqual((adapter, node), (123, 0))
            if segment == 1:
                return -2147467259
            result = ctypes.cast(target, ctypes.POINTER(_MemoryInfo)).contents
            result.usage = 110
            result.budget = 240
            return 0

        with patch("benchmarks.dxgi_memory._slot", return_value=query):
            adapter, = memory.sample()["adapters"]
        self.assertEqual(adapter["local"], {"usage_bytes": 110, "budget_bytes": 240})
        self.assertEqual(adapter["non_local"], {"error": "0x80004005"})
        with patch("benchmarks.dxgi_memory._release") as release:
            memory.close()
            memory.close()
        release.assert_called_once_with(123)
        self.assertEqual(memory.sample()["adapters"], [])
