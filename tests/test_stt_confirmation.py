"""Dry tests for the one-take confirmation. No models or microphone."""

from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmarks.stt_characterization import run_stt_confirmation as diagnostic
from benchmarks.stt_characterization import stt_input_comparison as comparison


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "realtek.wav"
        pcm = bytes(32000) + struct.pack("<hh", 600, -600) * 2400 + bytes(6400)
        self.raw = diagnostic.corpus.wav_bytes(pcm)
        self.path.write_bytes(self.raw)
        pin = patch.multiple(diagnostic, WAV_SHA256=diagnostic.corpus.sha(self.raw),
                             PCM_SHA256=diagnostic.corpus.sha(pcm))
        pin.start()
        self.addCleanup(pin.stop)

    def test_inspection_labels_the_actual_source_and_rejects_modified_bytes(self):
        raw, _entry, capture = diagnostic.inspect_take(self.path)
        self.assertEqual(raw, self.raw)
        self.assertEqual(capture["device"]["name"], "pTron Bluetooth")
        self.assertEqual(capture["device"]["selection_index"], 2)
        self.assertIsNone(capture["device"]["host_api"])
        self.path.write_bytes(raw[:-2])
        with self.assertRaisesRegex(ValueError, "WAV digest"):
            diagnostic.inspect_take(self.path)

    def test_model_mismatch_and_missing_live_confirmation_do_not_call_the_runner(self):
        with patch.object(diagnostic.runner, "run_session") as run_session:
            with self.assertRaisesRegex(ValueError, "approved pilot fingerprint"):
                diagnostic.confirm(self.path, *diagnostic.inspect_take(self.path), (None, None, None, "wrong"))
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                diagnostic.main(["--authorize-live"])
            run_session.assert_not_called()
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_one_session_scores_the_pinned_clip_and_removes_staging(self):
        def session_run(session, entries, staged_root, _evidence, _contract, _manager, emit, private):
            (attempt,) = session["attempts"]
            self.assertFalse(attempt["warmup"])
            clip = attempt["clip_id"]
            self.assertEqual(list(entries), [clip])
            self.assertEqual((staged_root / "development" / f"{clip}.wav").read_bytes(), self.raw)
            diagnostic.runner.corpus.read_clip(staged_root / "development", entries[clip])
            emit({**attempt, "status": "OK", "elapsed_ns": 2})
            diagnostic.runner.append(private, {"attempt_id": attempt["attempt_id"], "clip_id": clip,
                                               "input_sha256": diagnostic.PCM_SHA256, "text": diagnostic.REFERENCE})
            return False, {"worker": {"job_empty_verified": True, "job_peak_commit_bytes": 150},
                           "cleanup_verified": True, "lease_released": True, "sampled_visible_tree_peak": {}}

        contract = (None, None, None, diagnostic.APPROVED_MODEL)
        with patch.object(diagnostic.runner, "run_session", side_effect=session_run) as run_session, \
                patch.object(diagnostic.runner, "get_resource_manager"), redirect_stdout(io.StringIO()):
            self.assertEqual(diagnostic.confirm(self.path, *diagnostic.inspect_take(self.path), contract), 0)
            run_session.assert_called_once()
        result_path, = self.path.parent.glob("stt-confirmation-*/result.json")
        result = diagnostic.corpus.read_json(result_path)
        self.assertEqual(result["recognition"]["wer"], 0)
        self.assertTrue(result["recognition"]["exact_match"])
        self.assertNotIn(diagnostic.REFERENCE, result_path.read_text(encoding="utf-8"))
        self.assertFalse(list(result_path.parent.glob("input-*")))
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_admission_denial_has_no_score_and_no_retry(self):
        job = {"failure": "ADMISSION_DENIED", "admission": "BLOCKED_INSUFFICIENT_HEADROOM",
               "cleanup_verified": True, "sampled_visible_tree_peak": {}}
        contract = (None, None, None, diagnostic.APPROVED_MODEL)
        with patch.object(diagnostic.runner, "run_session", return_value=(True, job)) as run_session, \
                patch.object(diagnostic.runner, "get_resource_manager"), redirect_stdout(io.StringIO()):
            self.assertEqual(diagnostic.confirm(self.path, *diagnostic.inspect_take(self.path), contract), 2)
            run_session.assert_called_once()
        result_path, = self.path.parent.glob("stt-confirmation-*/result.json")
        result = diagnostic.corpus.read_json(result_path)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["reason"], "BLOCKED_INSUFFICIENT_HEADROOM")
        self.assertNotIn("recognition", result)

    def test_gain_preserves_samples_and_caps_peak(self):
        pcm = struct.pack("<hhhh", 3000, -90, 90, -3000)
        adjusted, levels = comparison.gain_only(pcm, (1, 3))
        samples = struct.unpack("<hhhh", adjusted)
        self.assertEqual(samples[0], -samples[3])
        self.assertEqual(samples[1], -samples[2])
        self.assertGreater(abs(samples[1]), 90)
        self.assertLessEqual(levels["peak_after_dbfs"], -3)
        self.assertEqual(len(adjusted), len(pcm))

    def test_comparison_does_not_record_or_retry_after_blocked_gain_run(self):
        raw, entry, record = diagnostic.inspect_take(self.path)
        folder = self.path.parent / comparison.BASELINE_RUN
        folder.mkdir()
        path = folder / "result.json"
        diagnostic.runner.json_file(path, {"status": "COMPLETE", "attempts": [{"clip_id": entry["clip_id"]}],
                                           "recognition": {"wer": .57}})
        with patch.object(comparison, "BASELINE_RESULT_SHA256", diagnostic.runner.file_hash(path)), \
                patch.object(diagnostic, "run_take", return_value={"status": "BLOCKED"}) as run, \
                patch.object(comparison, "record_realtek") as capture, redirect_stdout(io.StringIO()):
            self.assertEqual(comparison.compare(self.path, raw, record, (None, None, None, diagnostic.APPROVED_MODEL)), 2)
            capture.assert_not_called()
            run.assert_called_once()
        adjusted_entry = run.call_args.args[2]
        self.assertEqual(adjusted_entry["frames"], entry["frames"])
        self.assertNotEqual(adjusted_entry["pcm_sha256"], entry["pcm_sha256"])

    def test_comparison_runs_two_independent_decodes_and_keeps_the_baseline(self):
        raw, entry, record = diagnostic.inspect_take(self.path)
        folder = self.path.parent / comparison.BASELINE_RUN
        folder.mkdir()
        path = folder / "result.json"
        baseline = {"status": "COMPLETE", "attempts": [{"clip_id": entry["clip_id"]}],
                    "recognition": {"wer": .57}, "observed_model": "same"}
        diagnostic.runner.json_file(path, baseline)
        baseline_hash = diagnostic.runner.file_hash(path)
        result = {"status": "COMPLETE", "recognition": {"wer": 0}, "observed_model": "same"}
        with patch.object(comparison, "BASELINE_RESULT_SHA256", baseline_hash), \
                patch.object(diagnostic, "run_take", return_value=result) as run, \
                patch.object(comparison, "record_realtek", return_value=(raw, entry, record)) as capture, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(comparison.compare(self.path, raw, record, (None, None, None, diagnostic.APPROVED_MODEL)), 0)
            capture.assert_called_once()
            self.assertEqual([call.args[0].name for call in run.call_args_list], ["ptron-gain", "realtek"])
            self.assertTrue(all(call.kwargs["show_hypothesis"] for call in run.call_args_list))
        self.assertEqual(diagnostic.runner.file_hash(path), baseline_hash)
        comparison_path, = self.path.parent.glob("stt-comparison-*/comparison.json")
        self.assertEqual(diagnostic.corpus.read_json(comparison_path)["results"]["ptron_original"], baseline)

    def test_realtek_selection_preserves_audio_and_records_endpoint_metadata(self):
        devices = [{"name": name, "hostapi": index, "max_input_channels": 1}
                   for index, name in enumerate(("pTron Bluetooth", "Microphone Array (Realtek(R) Audio)"))]
        audio = SimpleNamespace(query_devices=lambda: devices, query_hostapis=lambda _: {"name": "MME"},
                                check_input_settings=lambda **_: None, PortAudioError=OSError)
        playback = SimpleNamespace(PlaySound=lambda *_: None, SND_MEMORY=4, SND_NODEFAULT=2)
        pcm, _, _ = diagnostic.inspect_audio(self.raw, self.path.name, {})
        with patch.dict(sys.modules, sounddevice=audio, winsound=playback), \
                patch("builtins.input", return_value="1"), patch.object(comparison, "print_measurements"), \
                patch.object(comparison, "capture_with_ready", return_value=(pcm, {"speak": 3})) as capture, \
                redirect_stdout(io.StringIO()):
            wav, _, metadata = comparison.record_realtek(self.path.parent)
        capture.assert_called_once()
        self.assertEqual(capture.call_args.args[:3], (1, audio, diagnostic.REFERENCE))
        self.assertEqual(wav, (self.path.parent / "realtek-original.wav").read_bytes())
        self.assertEqual(wav, self.raw)
        self.assertEqual(metadata["device"], {"name": devices[1]["name"], "selection_index": 1, "host_api": "MME"})
