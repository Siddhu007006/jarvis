from types import SimpleNamespace
import unittest

from benchmarks.runtime_budget import MIB, headroom, integrated_verdict


class RuntimeBudgetTests(unittest.TestCase):
    def test_host_refusal_is_independent_of_the_recorded_job_budget(self):
        sample = SimpleNamespace(available_mib=900., commit_headroom_bytes=850 * MIB)
        self.assertTrue(headroom(sample, 64 * MIB))
        self.assertFalse(headroom(sample, 96 * MIB))
        sample.commit_headroom_bytes = None
        self.assertFalse(headroom(sample, 0))
        sample.commit_headroom_bytes = 4096 * MIB
        sample.available_mib = 600.
        self.assertFalse(headroom(sample, 32 * MIB))

    def test_functional_adaptation_cannot_pass_full_render_path(self):
        evidence = {"status": "PASS", "rows": []}
        self.assertEqual(integrated_verdict(evidence), "FIDELITY_UNVERIFIED")
        evidence["rows"] = [{"stage": "voice_turn", "render": "live_3d", "pressure": "moderate"},
                            {"stage": "soak", "render": "live_3d", "pressure": "high"}]
        self.assertEqual(integrated_verdict(evidence), "FUNCTIONAL_WITH_ADAPTATION")
        evidence["rows"][1]["pressure"] = "moderate"
        self.assertEqual(integrated_verdict(evidence), "FUNCTIONAL_WITH_FULL_RENDER_PATH")
        self.assertEqual(integrated_verdict({"status": "BLOCKED_WAKE_HEADROOM"}), "RUNTIME_ADMISSION_BLOCKED")
