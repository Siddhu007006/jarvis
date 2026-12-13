import unittest

from benchmarks.nvml_activity import NvmlActivity, ProcessSample


class NvmlActivityTests(unittest.TestCase):
    def test_only_owned_pid_is_emitted_and_unavailable_device_is_explicit(self):
        reader = NvmlActivity.__new__(NvmlActivity)
        reader.error = None
        reader.device = None
        reader.pid = 40
        reader.last_sample = 0
        reader.buffer = (ProcessSample * 2)()
        reader.adapter_rates = lambda *_: 3

        def rates(_device, entries, size, previous):
            self.assertEqual(previous, 0)
            entries[0] = ProcessSample(40, 100, 17, 3, 0, 0)
            entries[1] = ProcessSample(88, 120, 77, 18, 0, 0)
            self.assertEqual(size._obj.value, 2)
            return 0

        reader.process_rates = rates
        sample = reader.sample()
        self.assertEqual(sample["adapter_status"], 3)
        self.assertIsNone(sample["adapter_gpu_percent"])
        self.assertEqual(sample["jarvis_root_samples"], [
            {"timestamp_us": 100, "sm_percent": 17, "memory_controller_percent": 3}
        ])
        self.assertEqual(reader.last_sample, 120)
