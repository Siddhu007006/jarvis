"""Checkpoint 2 dry acceptance. Synthetic PCM and fake models only."""

import base64
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from benchmarks.stt_characterization import checkpoint2_corpus as corpus, checkpoint2_metrics as metrics
from benchmarks.stt_characterization import run_checkpoint2 as runner
from core import resource_manager as resources
from core.isolated_worker import lifecycle, protocol as wire, whisper_characterization as whisper

if sys.platform == "win32":
    from core.isolated_worker import worker


CLIP = "a" * 32
PCM = struct.pack("<hhhh", 10, -20, 10, -20)
GIB = 1 << 30


def packet(data, number=1, kind=wire.Kind.REQUEST):
    return wire.Frame(kind, number, b"I" * 16, data, wire.BENCHMARK_VERSION)


def begin(pcm=PCM):
    return {"op": "BEGIN_AUDIO", "clip_id": CLIP, "sha256": corpus.sha(pcm), "bytes": len(pcm),
            "rate_hz": 16000, "channels": 1, "encoding": "pcm_s16le"}


def chunk(pcm=PCM, index=0):
    return {"op": "AUDIO_CHUNK", "clip_id": CLIP, "index": index, "pcm": base64.b64encode(pcm).decode()}


def decode(pcm=PCM):
    return {"op": "TRANSCRIBE_AUDIO", "clip_id": CLIP, "sha256": corpus.sha(pcm)}


def lease_for(manager):
    return manager.request_characterization(run_id="checkpoint2-dry", fingerprint="b" * 64,
                max_commit_bytes=2 * GIB, page_size=4096, baseline=baseline_rows()).lease


def baseline_rows():
    start = time.monotonic() - 10.1
    snapshot = resources.ResourceSnapshot(6 * 1024, .5, 0, resources.MemoryPressure.NORMAL, None, None, 8 * GIB)
    return tuple(resources.CharacterizationSample(start + index / 4, snapshot) for index in range(41))


class ProtocolTests(unittest.TestCase):
    def test_frame_bounds_format_and_private_field_rejection(self):
        for invalid in (begin() | {"bytes": wire.PCM_LIMIT + 2}, begin() | {"bytes": 3},
                        begin() | {"channels": True}, begin() | {"rate_hz": 24000},
                        begin() | {"reference": "private"}, chunk() | {"pcm": "x" * 90000},
                        chunk() | {"index": wire.MAX_AUDIO_CHUNKS}):
            with self.subTest(op=invalid["op"]), self.assertRaises(wire.ProtocolError):
                wire.encode(packet(invalid))
        frame = packet(chunk(b"0" * wire.PCM_CHUNK))
        self.assertEqual(list(wire.Decoder(wire.BENCHMARK_VERSION).feed(wire.encode(frame))), [frame])
        with self.assertRaises(wire.ProtocolError):
            wire.encode(wire.Frame(wire.Kind.REQUEST, 1, b"I" * 16, begin(), wire.CHARACTERIZATION_VERSION))

    @unittest.skipUnless(sys.platform == "win32", "Windows worker")
    def test_partial_duplicate_out_of_order_and_wrong_hash_clear_state(self):
        for actions in ((decode(),), (chunk(index=1),), (chunk(), chunk()), (chunk(b"invalid"),),
                        (chunk(b"0" * len(PCM)), decode()), (chunk() | {"pcm": "%%%%"},),
                        (chunk() | {"clip_id": "b" * 32},), (begin(),)):
            with self.subTest(actions=actions):
                transfer = worker.AudioTransfer()
                transfer.receive(begin())
                with self.assertRaises(worker.wire.ProtocolError):
                    for action in actions:
                        transfer.receive(action)
                self.assertEqual(transfer.buffer, bytearray())
                self.assertIsNone(transfer.clip_id)
        transfer = worker.AudioTransfer()
        largest = b"a\x00" * (wire.PCM_LIMIT // 2)
        transfer.receive(begin(largest))
        for index, start in enumerate(range(0, len(largest), wire.PCM_CHUNK)):
            transfer.receive(chunk(largest[start:start + wire.PCM_CHUNK], index))
        response, value = transfer.receive(decode(largest))
        self.assertEqual((response["sha256"], value), (corpus.sha(largest), largest))
        self.assertFalse(transfer.buffer)

    @unittest.skipUnless(sys.platform == "win32", "Windows worker")
    def test_warm_dispatch_reuses_model_for_independent_audio(self):
        class Fake:
            model = None
            calls = []
            def load(self, _snapshot, _requested):
                self.model = object()
                self.calls.append("load")
                return {}
            def transcribe_audio(self, pcm):
                self.calls.append(bytes(pcm))
                return {"text": "", "segments": 0, "elapsed_ns": 3, "decode_ns": 2, "integrity_ns": 1}

        fake = Fake()
        requests = [packet({}, 0, wire.Kind.HELLO),
                    packet({"op": "LOAD_MODEL", "snapshot": "unused", "requested": "d" * 64}),
                    *[packet(data, index) for index, data in enumerate(
                        (begin(), chunk(), decode(), begin(PCM[::-1]), chunk(PCM[::-1]), decode(PCM[::-1])), 2)],
                    packet({}, 8, wire.Kind.SHUTDOWN)]
        module = SimpleNamespace(offline=lambda: None, WhisperExperiment=lambda **_: fake,
                                 CharacterizationError=whisper.CharacterizationError)
        with (patch.dict(sys.modules, {"whisper_characterization": module}),
              patch.object(worker.os, "read", side_effect=[b"".join(map(wire.encode, requests))]),
              patch.object(worker, "send") as send):
            worker.run_characterization(benchmark=True)
        self.assertEqual(fake.calls, ["load", PCM, PCM[::-1]])
        self.assertEqual(send.call_count, len(requests))
        self.assertEqual(send.call_args.args[0], wire.Kind.ACK)

    def test_model_fingerprint_is_separate_and_mismatch_fails_before_import(self):
        with (patch.object(whisper, "assets", return_value=({"weights": "hash"}, {"asset": (1,)})),
              patch.object(whisper, "version", return_value="1.0")):
            legacy, _ = whisper.requested("fake")
            benchmark, _ = whisper.requested("fake", benchmark=True)
        self.assertIn("fixture", legacy)
        self.assertNotIn("fixture", benchmark)
        self.assertNotEqual(whisper.digest(legacy), whisper.digest(benchmark))
        with (patch.object(whisper, "offline"),
              patch.object(whisper, "requested", return_value=(benchmark, {}))):
            with self.assertRaisesRegex(whisper.CharacterizationError, "ASSET_MISMATCH"):
                whisper.WhisperExperiment(benchmark=True).load("fake", "a" * 64)

    def test_warm_decode_consumes_generator_with_no_previous_context(self):
        model = Mock()
        observed = []
        def generate(pcm, **options):
            self.assertFalse(options["condition_on_previous_text"])
            def iterator():
                for text in ("one", "two"):
                    observed.append(text)
                    yield SimpleNamespace(text=text)
            return iterator(), None
        model.transcribe.side_effect = generate
        experiment = whisper.WhisperExperiment(benchmark=True)
        experiment.model, experiment.original = model, ({}, {})
        with patch.object(whisper, "assets", return_value=experiment.original):
            self.assertEqual(experiment.transcribe_audio(PCM)["text"], "one two")
            self.assertEqual(experiment.transcribe_audio(PCM)["text"], "one two")
        self.assertEqual(observed, ["one", "two"] * 2)

    @unittest.skipUnless(sys.platform == "win32", "native Windows Job Object")
    def test_native_benchmark_handshake_cancellation_and_verified_cleanup_without_model(self):
        manager = resources.ResourceManager()
        lease = lease_for(manager)
        self.assertIsNotNone(lease)
        instance = lifecycle.IsolatedWorker(characterization=lease, benchmark=True)
        try:
            instance.start()
            instance.ping()
            self.assertEqual(instance.inspect_job()["job_commit_limit_bytes"], lease.budget)
            instance.abort("CANCELLED")
        finally:
            stopped = instance.stop()
            released = lease.finish(cleanup_verified=stopped)
        self.assertTrue(stopped and released)
        self.assertTrue(instance.snapshot()["job_empty_verified"])
        self.assertEqual(instance.snapshot()["io_threads_alive"], 0)
        self.assertEqual(manager.active_lease_count, 0)

    def test_parent_cancels_during_staging_and_releases_sequence_lock(self):
        lease = lease_for(resources.ResourceManager())
        instance = lifecycle.IsolatedWorker(characterization=lease, benchmark=True)
        instance._model_loaded = True
        with (patch.object(instance, "_operation", side_effect=KeyboardInterrupt), patch.object(instance, "abort") as abort,
              self.assertRaises(KeyboardInterrupt)):
            instance.transcribe_audio(CLIP, PCM, corpus.sha(PCM))
        abort.assert_called_once_with("AUDIO_TRANSFER_ABORTED")
        self.assertFalse(instance._audio_lock.locked())
        self.assertTrue(lease.finish(cleanup_verified=True))

    def test_unverified_cleanup_retains_attached_lease(self):
        manager = resources.ResourceManager()
        lease = lease_for(manager)
        lease.attach(b"I" * 16)
        self.assertFalse(lease.finish(cleanup_verified=False))
        self.assertFalse(lease.finish(cleanup_verified=True))
        self.assertEqual(manager.active_lease_count, 1)
        lease.attest_cleanup(b"I" * 16)
        self.assertTrue(lease.finish(cleanup_verified=True))


class CorpusTests(unittest.TestCase):
    def test_resume_after_interruption_and_seal(self):
        short = [p for p in corpus.prompts("development") if p["length"] == "short"][:2]
        audio = PCM * 4000
        speech = (0, 16000)
        device = {"name": "fake"}
        with (tempfile.TemporaryDirectory() as tmp, patch.object(corpus, "prompts", return_value=short)):
            root = Path(tmp)
            first = Mock(side_effect=[(audio, speech, device), KeyboardInterrupt])
            with self.assertRaises(KeyboardInterrupt):
                corpus.record_session(root, "development", first, tell=lambda _: None)
            draft = corpus.read_draft(root / "development", "development")
            self.assertEqual(len(draft["entries"]), 1)
            second = Mock(return_value=(audio[::-1], speech, device))
            self.assertEqual(corpus.record_session(root, "development", second, tell=lambda _: None), 2)
            second.assert_called_once_with(short[1])
            digest = corpus.seal(root, "development")
            self.assertEqual(corpus.sealed(root, "development")[0]["sha256"], digest)
            with self.assertRaisesRegex(ValueError, "sealed"):
                corpus.record_session(root, "development", second, tell=lambda _: None)

    def test_split_leakage_format_clipping_and_speech_boundaries(self):
        with patch.object(corpus, "sealed", side_effect=[({}, {CLIP}, {"x"}), ({}, {"y"}, {"x"})]):
            with self.assertRaisesRegex(ValueError, "leak"):
                corpus.load_corpus(Path("unused"))
        for pcm in (b"", b"x", b"\x00\x80", b"\x00\x00", PCM * 50000):
            with self.assertRaises(ValueError):
                corpus.pcm_check(pcm)
        with self.assertRaises(ValueError):
            corpus.check_boundaries(192000, (0, 160001), "long")
        self.assertEqual([len(corpus.prompts(split)) for split in corpus.SPLITS], [24, 72])
        self.assertEqual(len({p["reference"] for split in corpus.SPLITS for p in corpus.prompts(split)}), 96)

    def test_wav_header_and_checksum_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            pcm = PCM * 4000
            raw = corpus.wav_bytes(pcm)
            path = directory / (CLIP + ".wav")
            path.write_bytes(raw)
            entry = {"clip_id": CLIP, "wav_sha256": corpus.sha(raw), "pcm_sha256": corpus.sha(pcm),
                     "frames": len(pcm) // 2, "speech_frames": [0, 16000], "length": "short"}
            self.assertEqual(corpus.read_clip(directory, entry), pcm)
            with self.assertRaisesRegex(ValueError, "WAV digest"):
                corpus.read_clip(directory, entry | {"wav_sha256": "b" * 64})
            wrong_rate = raw[:24] + struct.pack("<I", 8000) + raw[28:]
            path.write_bytes(wrong_rate)
            with self.assertRaisesRegex(ValueError, "16 kHz"):
                corpus.read_clip(directory, entry | {"wav_sha256": corpus.sha(wrong_rate)})


class MetricsAndRunnerTests(unittest.TestCase):
    def test_wer_counts_normalization_and_threshold(self):
        self.assertEqual(metrics.word_errors("DON'T stop, please.", "don t go please now"), (1, 0, 1, 4))
        self.assertEqual(metrics.word_errors("a b c", "a c"), (0, 1, 0, 3))
        self.assertEqual(metrics.word_errors("one two", ""), (0, 2, 0, 2))
        self.assertEqual(metrics.word_errors("a b", "b a"), (2, 0, 0, 2))
        for errors, expected in (((8, 0, 0, 100), "TARGET_MET"), ((9, 0, 0, 100), "TARGET_NOT_MET")):
            self.assertEqual(metrics.accuracy_summary([{"clip_id": CLIP, "stratum": "q", "errors": errors}], 1)["verdict"], expected)
        self.assertEqual(metrics.accuracy_summary([], 1)["verdict"], "INCONCLUSIVE")

    def test_strict_p95_and_failed_attempt_accounting(self):
        fast = {"status": "OK", "elapsed_ns": metrics.LIMIT_NS - 1, "clip_id": CLIP}
        equal = dict(fast, elapsed_ns=metrics.LIMIT_NS)
        timeout = {"status": "TIMEOUT", "clip_id": CLIP}
        denied = {"status": "ADMISSION_DENIED", "clip_id": CLIP}
        summarize = lambda rows: metrics.latency_summary(rows, 500, bootstrap=False)
        self.assertEqual(summarize([fast] * 475 + [timeout] * 25)["verdict"], "TARGET_MET")
        self.assertEqual(summarize([fast] * 474 + [equal] + [timeout] * 25)["verdict"], "TARGET_NOT_MET")
        self.assertEqual(summarize([fast] * 474 + [denied] * 26)["verdict"], "INCONCLUSIVE")
        self.assertEqual(summarize([fast] * 475)["verdict"], "INCONCLUSIVE")
        self.assertIsNone(summarize([fast] * 475 + [timeout] * 25)["all_attempt_ns"]["p99"])
        self.assertAlmostEqual(metrics.wilson(5, 10)[0], .236593, places=5)
        self.assertEqual(metrics.cluster_interval([[[1], [2]]], sum, repeats=20, seed=11),
                         metrics.cluster_interval([[[1], [2]]], sum, repeats=20, seed=11))

    def test_schedule_is_balanced_and_privacy_boundary_is_allowlisted(self):
        def clips(split):
            return [{**prompt, "clip_id": hashlib.sha256(prompt["reference"].encode()).hexdigest()[:32]}
                    for prompt in corpus.prompts(split)]
        plan = runner.schedule(clips("development"), clips("heldout"))
        self.assertEqual(plan, runner.schedule(clips("development"), clips("heldout")))
        all_attempts = [a for session in plan for a in session["attempts"]]
        self.assertEqual(sum(not a["warmup"] for a in all_attempts), 2000)
        self.assertEqual(sum(a["wer_primary"] for a in all_attempts), 72)
        self.assertLessEqual(max(len(s["attempts"]) for s in plan), 13)
        row = runner.public_attempt(all_attempts[0] | {"reference": "secret"}, "OK", timings={
            "elapsed_ns": 1, "decode_ns": 1, "integrity_ns": 0, "staging_ns": 1,
            "round_trip_ns": 1, "input_validation_ns": 0, "request_id": 3,
            "text": "private hypothesis", "sha256": "private digest"})
        self.assertNotIn("private", json.dumps(row))
        self.assertNotIn("secret", json.dumps(row))

    def test_live_gate_precedes_mutex_and_model(self):
        with (patch.object(runner, "exclusive_smoke") as mutex, patch.object(runner, "model_contract") as model,
              patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit)):
            runner.main(["run", "--root", str(Path(tempfile.gettempdir()) / "dry-private"),
                        "--contract", metrics.CONTRACT_SHA256, "--confirm-private-local"])
        mutex.assert_not_called()
        model.assert_not_called()

    def test_contained_session_ledger_using_fake_worker_and_synthetic_payload(self):
        for cleanup in (True, False):
            with self.subTest(cleanup=cleanup), tempfile.TemporaryDirectory() as tmp:
                manager = resources.ResourceManager()
                config = {"fake": "model"}
                requested = whisper.digest(config)
                effective = {"device": "cpu", "device_index": [0], "num_workers": 1, "sampling_rate": 16000,
                             "compute_type": "int8_float32"}
                def collector():
                    thread = Mock()
                    thread.is_alive.return_value = False
                    return SimpleNamespace(thread=thread, stop=threading.Event(), error=None,
                                           samples=2, live_samples=1, peaks={})
                safety, telemetry, watchdog = collector(), collector(), collector()
                safety.baseline = baseline_rows
                watchdog.check = lambda: None
                captured = []
                def fake_worker(characterization, **options):
                    self.assertEqual(options, {"benchmark": True})
                    w = Mock()
                    w.benchmark_instance_id = "a" * 32
                    w.start.side_effect = lambda: characterization.attach(b"fake-instance")
                    def stop():
                        if cleanup:
                            characterization.attest_cleanup(b"fake-instance")
                        return cleanup
                    w.stop.side_effect = stop
                    w.snapshot.return_value = {"state": "stopped", "stop_mode": "graceful", "cleanup_verified": cleanup,
                        "job_empty_verified": cleanup, "job_peak_commit_bytes": 4096, "io_threads_alive": 0 if cleanup else 1,
                        "exits": {}, "characterization_identity": {"verified_commit_limit_bytes": characterization.budget}}
                    w.load_model.return_value = {"effective": effective, "elapsed_ns": 10,
                        "observed": whisper.observed_fingerprint(requested, effective, benchmark=True)}
                    w.transcribe_audio.return_value = {"elapsed_ns": 10, "decode_ns": 8, "integrity_ns": 1,
                        "input_validation_ns": 1, "staging_ns": 1, "round_trip_ns": 11, "request_id": 3,
                        "text": "private fake words"}
                    captured.append(w)
                    return w
                session = {"session_id": "quiet-warm-test", "attempts": [
                    {"attempt_id": f"t{i}", "clip_id": CLIP, "condition": "quiet/warm", "warmup": False,
                     "wer_primary": i == 0} for i in range(2)]}
                entry = {"clip_id": CLIP, "split": "heldout", "pcm_sha256": corpus.sha(PCM)}
                rows, private = [], io.BytesIO()
                with (patch.object(runner, "SafetySampler", return_value=safety),
                      patch.object(runner, "EvidenceSampler", return_value=telemetry),
                      patch.object(runner, "Watchdog", return_value=watchdog),
                      patch.object(lifecycle, "IsolatedWorker", side_effect=fake_worker),
                      patch.object(corpus, "read_clip", return_value=PCM),
                      patch.object(whisper, "requested", return_value=(config, {}))):
                    halted, job = runner.run_session(session, {CLIP: entry}, Path(tmp), Path(tmp),
                        (Path("unused"), config, {}, requested), manager, rows.append, private)
                self.assertEqual([row["status"] for row in rows], ["OK", "OK"])
                captured[0].load_model.assert_called_once()
                self.assertEqual(captured[0].transcribe_audio.call_count, 2)
                self.assertEqual(halted, not cleanup)
                self.assertEqual(job["lease_released"], cleanup)
                self.assertEqual(manager.active_lease_count, int(not cleanup))
                self.assertIn(b"private fake words", private.getvalue())
                self.assertNotIn("private fake words", json.dumps([rows, job]))


if __name__ == "__main__":
    unittest.main()
