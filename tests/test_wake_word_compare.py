from hashlib import sha256
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from benchmarks.desktop_voice_runtime import run, synthesis_failure_signals
from benchmarks.wake_word_compare import BLOCK, evaluate_vosk_heap_reclaim, load_clips, overlap, replay, summarize


class WakeComparisonTests(unittest.TestCase):
    def test_heap_reclaim_diagnostic_keeps_distinct_memory_stages(self):
        probe = Mock()
        heapmin, getheap, compact = Mock(return_value=0), Mock(return_value=123), Mock(return_value=4096)
        with patch("benchmarks.wake_word_compare.VoskProbe", return_value=probe), \
             patch("benchmarks.wake_word_compare.resource", side_effect=[{"stage": x} for x in
                   ("loaded", "released", "heapmin", "compact")]), \
             patch("benchmarks.wake_word_compare.virtual_memory_summary", side_effect=[{"stage": "loaded"},
                                                                                         {"stage": "released"}]), \
             patch("ctypes.CDLL", return_value=SimpleNamespace(_heapmin=heapmin)), \
             patch("ctypes.WinDLL", return_value=SimpleNamespace(GetProcessHeap=getheap, HeapCompact=compact)), \
             patch("ctypes.get_last_error", return_value=0), patch("ctypes.set_last_error"):
            result = evaluate_vosk_heap_reclaim(Path("model"), SimpleNamespace(pid=1), {"before": {}}, 0.)
        probe.reset.assert_called_once()
        self.assertEqual(result["status"], "MEASURED")
        self.assertEqual(result["memory"]["after_release"]["stage"], "released")
        self.assertEqual(result["memory"]["after_compact"]["stage"], "compact")
        self.assertEqual(result["virtual_memory"]["after_release"]["stage"], "released")
        compact.assert_called_once_with(123, 0)

    def test_playback_overlap_has_fixed_length_and_preserves_headroom(self):
        speech = struct.pack("<4h", 32000, 0, 0, -32000)
        bed = struct.pack("<4h", 32000, 0, 0, -32000)
        self.assertEqual(struct.unpack("<4h", overlap(speech, bed, 0)), (32767, 0, 0, -32767))
        self.assertEqual(overlap(speech, bytes(8), 0), speech)

    def test_native_synthesis_summary_does_not_store_process_output(self):
        result = synthesis_failure_signals(b"MK37_WINRT_SCRIPT_ENTERED\r\n", b"Error 8007000e. Private payload.")
        self.assertTrue(result["script_entered"])
        self.assertEqual(result["native_codes"], ["8007000e"])
        self.assertNotIn("Private", json.dumps(result))

    def test_cohort_checks_integrity_before_inference(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            samples = bytes(BLOCK * 2)
            fixture = base / "test.pcm"
            fixture.write_bytes(samples)
            manifest = base / "corpus.json"
            manifest.write_text(json.dumps([{"file": fixture.name, "sha256": sha256(samples).hexdigest(),
                                             "wake": False, "variant": "clean"}]))
            self.assertEqual(next(load_clips(base))[1], samples)
            fixture.write_bytes(b"\x01" * len(samples))
            with self.assertRaisesRegex(ValueError, "hash"):
                list(load_clips(base))

    def test_summary_separates_missed_wakes_from_false_activations(self):
        row = {"seconds": 2., "decode_ms": 3., "rss_bytes": 1500, "private_bytes": 2000}
        result = {"rows": [
            dict(row, wake=True, activation=True, audio_time_s=.9),
            dict(row, wake=True, activation=False, audio_time_s=None),
            dict(row, wake=False, activation=True, audio_time_s=1.5, activation_times_s=[1.5]),
        ]}
        summarize(result)
        self.assertEqual(result["summary"]["detected"], 1)
        self.assertEqual(result["summary"]["positive_clips"], 2)
        self.assertEqual(result["summary"]["false_activations"], 1)
        self.assertEqual(result["summary"]["negative_audio_seconds"], 2.)
        self.assertEqual(result["summary"]["median_detection_from_clip_start_s"], .9)

    def test_continuous_negative_rearms_without_counting_clip_time_twice(self):
        class Probe:
            def accept(self, _chunk):
                return True

            def reset(self):
                pass

        pcm = bytes(BLOCK * 2 * 43)
        hits = replay(Probe(), pcm, continuous=True)
        self.assertEqual(hits, [.1, 2.2, 4.3])
        result = {"rows": [{"seconds": 4.3, "decode_ms": 1., "rss_bytes": 0, "private_bytes": 0,
                            "variant": "media", "wake": False, "activation": True,
                            "audio_time_s": hits[0], "activation_times_s": hits}]}
        summarize(result)
        measured = result["continuous_negatives"]["media"]
        self.assertEqual(result["summary"]["false_activations"], 3)
        self.assertEqual(result["summary"]["negative_clips_triggered"], 1)
        self.assertEqual(measured["false_activations"], 3)
        self.assertAlmostEqual(measured["observed_false_activations_per_hour"], 3 * 3600 / 4.3)

    def test_soak_refusal_is_saved_before_starting_native_runtime(self):
        snapshot = SimpleNamespace(available_mib=600., commit_headroom_bytes=2**30)
        with TemporaryDirectory() as folder, patch("benchmarks.wake_word_compare.safe_to_start",
                                                    return_value=(snapshot, False)):
            destination = Path(folder) / "blocked"
            self.assertEqual(run(destination, avatar=True, soak_seconds=120, sample_nvidia=True), 1)
            report = json.loads((destination / "runtime.json").read_bytes())
            self.assertEqual(report["status"], "BLOCKED_START_HEADROOM")
            self.assertEqual(report["physical_mib"], 600.)
