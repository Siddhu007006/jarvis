"""Checkpoint 2 dry acceptance. Synthetic PCM and fake models only."""

import base64
from contextlib import nullcontext
import hashlib
import io
import json
import math
from pathlib import Path
import random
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
        with self.assertRaisesRegex(ValueError, r"10\.00006 s exceeds the hard 10\.000 s maximum"):
            corpus.check_boundaries(192000, (0, 160001), "long")
        with self.assertRaisesRegex(ValueError, r"12\.00006 s .*up to 12\.000 s"):
            corpus.check_boundaries(192001, (0, 160000), "long")
        with self.assertRaisesRegex(ValueError, r"0\.500 to 0\.250 s must be ordered"):
            corpus.check_boundaries(16000, (8000, 4000), "short")
        self.assertIsNone(corpus.check_boundaries(192000, (0, 160000), "long"))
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


class FastTrackTests(unittest.TestCase):
    def test_classifier_counts_and_strata_preserve_full_contract(self):
        self.assertEqual(metrics.contract_digest("full"),
                         "13522e5915bb405a8043cf5b1ef92c90b8d951a1d03c30515bc46c062f551b5b")
        self.assertNotEqual(metrics.contract_digest("fast-track"), metrics.contract_digest("full"))
        self.assertEqual(metrics.CONTRACT["trials_per_condition"], 500)
        dev, held = [corpus.prompts(split, "fast-track") for split in corpus.SPLITS]
        self.assertEqual(dev[:5], corpus.prompts("development")[:5])
        self.assertEqual({(p["condition"], p["category"]) for p in dev[5:]}, {("noise", "technical")})
        self.assertEqual((len(dev), len(held)), (8, 16))
        self.assertFalse({tuple(metrics.normalize(p["reference"])) for p in dev} &
                         {tuple(metrics.normalize(p["reference"])) for p in held})
        def identify(prompts):
            return [{**p, "clip_id": corpus.sha(p["reference"].encode())[:32]} for p in prompts]
        sessions = runner.schedule(identify(dev), identify(held), "fast-track")
        measured = [a for s in sessions for a in s["attempts"] if not a["warmup"]]
        self.assertEqual(len(measured), 80)
        for condition in metrics.CONTRACT["conditions"]:
            self.assertEqual(sum(a["condition"] == condition for a in measured), 20)
        self.assertEqual(len({a["clip_id"] for a in measured if a["wer_primary"]}), 16)
        pilot = runner.pilot_schedule(identify(dev))
        self.assertEqual(len(pilot), 4)
        self.assertEqual(sum(a["warmup"] for s in pilot for a in s["attempts"]), 2)
        self.assertEqual(len({a["clip_id"] for s in pilot for a in s["attempts"] if a["wer_primary"]}), 6)

    def test_reuse_is_byte_exact_and_resumes_the_next_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = Path(tmp).resolve()
            original, fast = owner / "original", owner / "fast"
            def takes(start, end):
                items = [(struct.pack("<hh", i, -i) * 8000, (0, 16000), {"name": "synthetic", "annotation": i})
                         for i in range(start, end)]
                return Mock(side_effect=items + [None])
            self.assertEqual(corpus.record_session(original, "development", takes(1, 6), tell=lambda _: None), 5)
            source_dir = original / "development"
            before = {path.name: path.read_bytes() for path in source_dir.iterdir()}
            source = corpus.read_draft(source_dir, "development")
            with self.assertRaisesRegex(ValueError, "separate"):
                corpus.reuse_development(original, original)
            corpus.reuse_development(original, fast)
            corpus.reuse_development(original, fast)
            target_dir = fast / "development"
            imported = corpus.read_draft(target_dir, "development", "fast-track")
            self.assertEqual(imported["entries"], source["entries"])
            for entry in imported["entries"]:
                name = entry["clip_id"] + ".wav"
                self.assertEqual((target_dir / name).read_bytes(), before[name])
            report, capture = [], takes(6, 9)
            self.assertEqual(corpus.record_session(fast, "development", capture, report.append, profile="fast-track"), 8)
            self.assertEqual(report[0], "development: 5/8 accepted")
            self.assertEqual(capture.call_args_list[0].args[0], corpus.prompts("development", "fast-track")[5])
            digest = corpus.seal(fast, "development", profile="fast-track")
            sealed = corpus.sealed(fast, "development", "fast-track")[0]
            self.assertEqual(sealed["sha256"], digest)
            self.assertEqual(sealed["manifest"]["entries"][:5], source["entries"])
            with self.assertRaisesRegex(ValueError, "identity"):
                corpus.sealed(fast, "development")
            self.assertEqual(before, {path.name: path.read_bytes() for path in source_dir.iterdir()})

    def test_fast_track_review_and_pilot_authorization_are_separate(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(runner, "exclusive_smoke") as mutex,
              patch.object(runner, "model_contract") as model, patch("sys.stderr", new=io.StringIO())):
            common = ["--root", tmp, "--profile", "fast-track", "--contract", metrics.contract_digest("fast-track")]
            for mode in ("pilot", "run"):
                with self.subTest(mode=mode), self.assertRaises(SystemExit):
                    runner.main([mode, *common, "--confirm-private-local", "--authorize-live",
                                 "--approved-model", "x", "--confirm-jarvis-stopped"])
            with self.assertRaises(SystemExit):
                corpus.main(["record", *common, "--split", "heldout", "--confirm-private-owner-session"])
        mutex.assert_not_called()
        model.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows benchmark metadata")
    def test_pilot_run_and_score_open_only_development_with_fake_worker(self):
        dev = [{"condition": condition, "category": "technical", "length": "short", "reference": "private phrase",
                "clip_id": f"{index + offset:032x}", "pcm_sha256": "a" * 64}
               for offset, condition in ((1, "quiet"), (5, "noise")) for index in range(3)]
        doc = {"sha256": "development", "manifest": {"entries": dev}}
        def fake_part(session, _entries, _root, part, _contract, _manager, emit, private):
            condition = session["attempts"][0]["condition"]
            job = {"session_id": session["session_id"], "condition": condition, "cleanup_verified": True,
                   "lease_released": True, "lease_within_deadline": True, "telemetry_samples": 1, "observed": "test",
                   "sampled_live": 1, "sampled_visible_tree_peak": {"private_bytes": 1, "working_set_bytes": 2}}
            runner.json_file(part / (session["session_id"] + "-job.json"), job)
            (part / (session["session_id"] + "-samples.jsonl")).write_bytes(b"{}\n")
            for attempt in session["attempts"]:
                emit(runner.public_attempt(attempt, "OK") | {"elapsed_ns": 10})
                if attempt["wer_primary"]:
                    runner.append(private, {"clip_id": attempt["clip_id"], "attempt_id": attempt["attempt_id"],
                                            "input_sha256": "a" * 64, "text": "private phrase"})
            return False, job
        with tempfile.TemporaryDirectory() as tmp:
            owner = Path(tmp).resolve()
            evidence = owner / "evidence"
            evidence.mkdir()
            with (patch.object(runner, "EVIDENCE", evidence), patch.object(runner, "source_hashes", return_value={}),
                  patch.object(runner, "model_contract", return_value=(Path("unused"), {}, {}, "fingerprint")),
                  patch.object(corpus, "sealed", return_value=(doc, set(), set())) as opened,
                  patch.object(corpus, "load_corpus", side_effect=AssertionError("held-out read")),
                  patch.object(runner, "run_session", side_effect=fake_part) as execute,
                  patch.object(runner, "exclusive_smoke", side_effect=nullcontext),
                  patch("sys.stdout", new=io.StringIO())):
                self.assertEqual(runner.run(owner, "fingerprint", profile="fast-track", pilot=True, max_sessions=1), 2)
                target = next(evidence.iterdir())
                self.assertIn("-checkpoint2-pilot-", target.name)
                first_commit = target / "parts" / "part-00001" / "commit.json"
                before = first_commit.read_bytes()
                self.assertEqual(runner.main(["resume", "--profile", "fast-track", "--root", str(owner),
                    "--contract", metrics.contract_digest("fast-track"), "--run-id", target.name,
                    "--approved-model", "fingerprint", "--authorize-pilot", "--confirm-private-local",
                    "--confirm-jarvis-stopped"]), 0)
                self.assertEqual(execute.call_count, 4)
                self.assertEqual(first_commit.read_bytes(), before)
                self.assertEqual(runner.score(owner, target.name, "fast-track"), 0)
                self.assertEqual([call.args[1] for call in opened.call_args_list], ["development"] * 3)
            score = corpus.read_json(target / "score.json")
            self.assertEqual((score["scope"], score["accuracy"]["scored"]), ("development-pilot", 6))
            self.assertNotIn("verdict", score)
            self.assertNotIn("private phrase", (target / "score.json").read_text())

    @unittest.skipUnless(sys.platform == "win32", "Windows benchmark interpreter")
    def test_resume_rejects_wrong_authorization_and_forged_run_type_before_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = Path(tmp).resolve()
            evidence = owner / "evidence"
            cases = (("checkpoint2-pilot", "fast-track", True), ("checkpoint2-fast-track", "fast-track", False),
                     ("checkpoint2", "full", False))
            for label, profile, pilot in cases:
                run_id = f"20261202T141325Z-{label}-11111111"
                folder = evidence / run_id
                (folder / "parts").mkdir(parents=True)
                plan = {"run_id": run_id, "contract": metrics.contract_digest(profile), "method": metrics.PROFILES[profile],
                        "corpus_manifests": ["dev"] if pilot else ["dev", "held"], "sources": {}}
                if pilot:
                    plan["pilot"] = True
                path = folder / "plan.json"
                runner.json_file(path, plan)
                base = ["resume", "--profile", profile, "--root", str(owner), "--contract", plan["contract"],
                        "--run-id", run_id, "--approved-model", "fingerprint", "--confirm-private-local",
                        "--confirm-jarvis-stopped"]
                with (patch.object(runner, "EVIDENCE", evidence), patch.object(runner, "source_hashes", return_value={}),
                      patch.object(runner, "exclusive_smoke", side_effect=nullcontext) as mutex,
                      patch.object(runner, "run", return_value=0) as execute, patch("sys.stderr", new=io.StringIO())):
                    wrong = ["--authorize-live", "--confirm-pilot-reviewed"] if pilot else ["--authorize-pilot"]
                    with self.assertRaises(SystemExit):
                        runner.main(base + wrong)
                    if label == "checkpoint2-fast-track":
                        with self.assertRaises(SystemExit):
                            runner.main(base + ["--authorize-live"])
                    execute.assert_not_called()
                    mutex.assert_not_called()
                    right = ["--authorize-pilot"] if pilot else ["--authorize-live", "--confirm-pilot-reviewed"]
                    self.assertEqual(runner.main(base + right), 0)
                    self.assertEqual(execute.call_args.kwargs["pilot"], pilot)
                    execute.reset_mock()
                    path.write_bytes(metrics.canonical({**plan, "pilot": not pilot}))
                    with self.assertRaisesRegex(runner.Blocked, "FROZEN_PLAN_MISMATCH"):
                        runner.main(base + right)
                    execute.assert_not_called()


class RecorderSpeechBoundaryTests(unittest.TestCase):
    @staticmethod
    def audio(duration, speech, *, noise=0, clicks=()):
        rng = random.Random(22)
        rate = wire.PCM_RATE
        samples = []
        for frame in range(round(duration * rate)):
            t = frame / rate
            sample = rng.randint(-noise, noise)
            if any(first <= t < last for first, last in speech):
                # Two harmonics with a changing envelope give repeatable voiced energy.
                sample += round((1700 + 500 * math.sin(2 * math.pi * 4 * t)) *
                                (math.sin(2 * math.pi * 170 * t) + .25 * math.sin(2 * math.pi * 340 * t)))
            if any(first <= t < last for first, last in clicks):
                sample += 5000 if frame % 2 else -5000
            samples.append(sample)
        return struct.pack(f"<{len(samples)}h", *samples)

    def assert_detected(self, pcm, first, last):
        detected = corpus.estimate_speech_boundaries(pcm)
        self.assertIsNotNone(detected)
        for actual, expected in zip(detected, (first, last)):
            self.assertAlmostEqual(actual / wire.PCM_RATE, expected, delta=.04)

    def test_quiet_speech_keeps_internal_pause(self):
        pcm = self.audio(2.5, [(0.4, 0.95), (1.4, 2.1)])
        self.assert_detected(pcm, .4, 2.1)

    def test_noisy_speech_rejects_isolated_keyboard_transients(self):
        pcm = self.audio(2.8, [(0.5, 1.0), (1.2, 2.1)], noise=1300,
                         clicks=[(.12, .14), (2.58, 2.6)])
        self.assert_detected(pcm, .5, 2.1)

    def test_long_noisy_clip_with_short_lead_in_and_tail(self):
        pcm = self.audio(11.8, [(0.6, 5.0), (5.4, 10.6)], noise=900)
        first, last = corpus.estimate_speech_boundaries(pcm)
        self.assertLess(abs(first / wire.PCM_RATE - .6), .04)
        self.assertLess(abs(last / wire.PCM_RATE - 10.6), .04)
        corpus.check_boundaries(len(pcm) // 2, (first, last), "long")

    def test_ambiguous_audio_produces_no_guess(self):
        for pcm in (b"", b"x", b"\0" * 32000, self.audio(2.0, [], noise=1500, clicks=[(.2, .22)])):
            with self.subTest(size=len(pcm)):
                self.assertIsNone(corpus.estimate_speech_boundaries(pcm))

    def review_take(self, pcm, keys, *, length="short"):
        playback = Mock(SND_MEMORY=1, SND_NODEFAULT=2)
        with (patch.dict(sys.modules, {"winsound": playback}), patch.object(corpus, "capture", return_value=pcm) as capture,
              patch("builtins.input", side_effect=keys), patch("builtins.print") as display):
            result = corpus.guided(0, {"name": "synthetic device"}, "synthetic room")(
                {"condition": "quiet", "length": length, "reference": "Open the calendar."})
        capture.assert_called_once_with(0)
        for call in playback.PlaySound.call_args_list:
            self.assertEqual(call.args[0], corpus.wav_bytes(pcm))
        return result, [str(call.args[0]) for call in display.call_args_list], playback.PlaySound.call_count

    def test_owner_confirms_estimate_and_playback_uses_original_pcm(self):
        pcm = self.audio(2.3, [(.4, 1.8)])
        result, messages, playback_calls = self.review_take(pcm, ["", "p", "a"])
        self.assertEqual(result[0], pcm)
        self.assertEqual(result[1], corpus.estimate_speech_boundaries(pcm))
        self.assertTrue(any("Detected speech" in line for line in messages))
        self.assertEqual(playback_calls, 2)

    def test_owner_can_correct_one_boundary_and_reject_invalid_edit(self):
        pcm = self.audio(2.3, [(.4, 1.8)])
        result, messages, _ = self.review_take(pcm, ["", "m", "1.80", "0.80", "m", "", "1.60", "a"])
        self.assertEqual(result[:2], (pcm, (6400, 25600)))
        self.assertTrue(any("Check the speech timestamps" in line for line in messages))
        self.assertTrue(any("Manual speech" in line for line in messages))

    def test_owner_can_enter_both_boundaries_when_no_estimate(self):
        pcm = self.audio(2.1, [], noise=1500)
        result, messages, _ = self.review_take(pcm, ["", "m", "0.30", "1.40", "a"])
        self.assertEqual(result[:2], (pcm, (4800, 22400)))
        self.assertTrue(any("No sustained speech boundary" in line for line in messages))

    def test_over_target_short_take_warns_and_can_be_confirmed(self):
        pcm = self.audio(4.2, [(.5, 3.7)])
        result, messages, _ = self.review_take(pcm, ["", "a"])
        self.assertEqual(result[:2], (pcm, (8000, 59200)))
        self.assertTrue(any("3.200 s is outside the short prompt target (up to 3.000 s)" in line for line in messages))

    def test_auto_confirmation_respects_hard_speech_limit(self):
        pcm = self.audio(12, [(.6, 11.3)])
        result, messages, _ = self.review_take(pcm, ["", "a", "q"], length="long")
        self.assertIsNone(result)
        self.assertTrue(any("10.70000 s exceeds the hard 10.000 s maximum" in line for line in messages))

    def test_short_long_coverage_reports_observed_overlap(self):
        entries = [{"condition": "quiet", "category": "command", "length": label,
                    "speech_frames": [0, duration * wire.PCM_RATE]}
                   for label, duration in (("short", 2), ("short", 4), ("long", 3), ("long", 5))]
        output = []
        corpus.report_duration_coverage(entries, output.append)
        self.assertIn("short median 3.000 s; long median 4.000 s", output[0])
        self.assertIn("durations overlap", output[1])

    def test_under_target_third_take_resumes_and_passes_seal_and_runner_reader(self):
        pcm = self.audio(5.82, [(.300, 4.880)])
        third, messages, _ = self.review_take(pcm, ["", "a"], length="long")
        self.assertEqual(third[:2], (pcm, (4800, 78080)))
        self.assertTrue(any("4.580 s is outside the long prompt target (6.000 to 10.000 s)" in line for line in messages))
        plan = corpus.prompts("development")
        original1, original2 = PCM * 4000, (PCM * 4000)[::-1]
        mic = {"name": "synthetic device"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "development"
            first_session = Mock(side_effect=[(original1, (0, 16000), mic), (original2, (0, 16000), mic), None])
            self.assertEqual(corpus.record_session(root, "development", first_session, tell=lambda _: None), 2)
            before = corpus.read_draft(folder, "development")
            resumed = Mock(side_effect=[third, None])
            output = []
            self.assertEqual(corpus.record_session(root, "development", resumed, tell=output.append), 3)
            self.assertEqual(output[0], "development: 2/24 accepted")
            resumed.assert_any_call(plan[2])
            after = corpus.read_draft(folder, "development")
            self.assertEqual(after["entries"][:2], before["entries"])
            self.assertEqual(after["corpus_id"], before["corpus_id"])
            self.assertEqual(after["contract"], before["contract"])
            # Seal the three-clip miniature using the same validation routines as the full split.
            with patch.object(corpus, "prompts", return_value=plan[:3]):
                self.assertEqual(corpus.seal(root, "development"), corpus.sealed(root, "development")[0]["sha256"])
            self.assertEqual(corpus.read_clip(folder, after["entries"][2]), pcm)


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
        pending = summarize([fast] * 475 + [{"status": "NOT_RUN", "clip_id": CLIP}] * 25)
        self.assertEqual((pending["verdict"], pending["pending"], pending["recorded"]), ("INCONCLUSIVE", 25, 475))
        self.assertIsNone(summarize([fast] * 475 + [timeout] * 25)["all_attempt_ns"]["p99"])
        self.assertAlmostEqual(metrics.wilson(5, 10)[0], .236593, places=5)
        self.assertEqual(metrics.cluster_interval([[[1], [2]]], sum, repeats=20, seed=11),
                         metrics.cluster_interval([[[1], [2]]], sum, repeats=20, seed=11))

    def test_warm_uncertainty_uses_physical_session_as_well_as_clip(self):
        rows = [{"condition": "quiet/warm", "clip_id": clip, "session_id": session,
                 "status": "OK", "elapsed_ns": elapsed}
                for clip in ("a", "b") for session, elapsed in (("p1", 1), ("p2", metrics.LIMIT_NS))]
        self.assertEqual(metrics.timely_cluster(rows), [0.0, 1.0])
        self.assertIsNone(metrics.timely_cluster([{**row, "session_id": None} for row in rows]))

    def test_checkpoint_resumes_pending_identity_and_rejects_uncommitted_part(self):
        def attempt(identity, *, warmup=False, primary=False):
            return {"attempt_id": identity, "clip_id": CLIP, "condition": "quiet/warm", "warmup": warmup,
                    "wer_primary": primary}
        plan = {"sessions": [{"session_id": "original", "attempts": [attempt("original-warmup", warmup=True),
                          attempt("first-primary", primary=True), attempt("second-later"), attempt("third-pending")]}]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            public, private = root / "public", root / "private"
            for directory in (public, private):
                (directory / "parts").mkdir(parents=True)
            runner.json_file(public / "plan.json", plan)
            digest = runner.file_hash(public / "plan.json")
            def fake_part(session, _entries, _root, part, _contract, _manager, emit, _private):
                job = {"session_id": session["session_id"], "condition": "quiet/warm", "cleanup_verified": True,
                       "lease_released": True, "lease_within_deadline": True, "telemetry_samples": 1}
                runner.json_file(part / (session["session_id"] + "-job.json"), job)
                emit(runner.public_attempt(session["attempts"][0], "OK"))
                emit(runner.public_attempt(session["attempts"][1], "TIMEOUT"))
                return True, job
            part = runner.next_part(plan, {}, 1)
            with patch.object(runner, "run_session", side_effect=fake_part):
                runner.execute_part(public, private, part, digest, digest, {}, root, None, None)
            recorded, jobs, _, previous, safe = runner.progress(public, private, plan)
            self.assertTrue(safe)
            self.assertEqual(recorded["first-primary"]["status"], "TIMEOUT")
            self.assertEqual(recorded["first-primary"]["wer_primary"], True)
            next_session = runner.next_part(plan, recorded, len(jobs) + 1)
            self.assertEqual([a["attempt_id"] for a in next_session["attempts"]],
                             ["part-00002-warmup", "second-later", "third-pending"])
            self.assertFalse(any(a["wer_primary"] for a in next_session["attempts"]))
            (public / "parts" / "part-00002").mkdir()
            runner.json_file(public / "parts" / "part-00002" / "claim.json",
                             {"session": next_session, "plan_sha256": digest, "previous_sha256": previous})
            with self.assertRaisesRegex(runner.Blocked, "UNVERIFIED_SESSION_BOUNDARY"):
                runner.progress(public, private, plan)

    def test_unverified_cleanup_boundary_cannot_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            public, private = root / "public", root / "private"
            for directory in (public, private):
                (directory / "parts").mkdir(parents=True)
            attempt = {"attempt_id": "a", "clip_id": CLIP, "condition": "quiet/process-cold",
                       "warmup": False, "wer_primary": False}
            plan = {"sessions": [{"session_id": "a", "attempts": [attempt]}]}
            runner.json_file(public / "plan.json", plan)
            digest = runner.file_hash(public / "plan.json")
            session = runner.next_part(plan, {}, 1)
            def fake_part(session, _entries, _root, part, _contract, _manager, emit, _private):
                job = {"session_id": session["session_id"], "condition": "quiet/process-cold",
                       "cleanup_verified": False, "lease_released": False, "telemetry_samples": 1}
                runner.json_file(part / (session["session_id"] + "-job.json"), job)
                emit(runner.public_attempt(attempt, "ADMISSION_DENIED"))
                return True, job
            with patch.object(runner, "run_session", side_effect=fake_part):
                runner.execute_part(public, private, session, digest, digest, {}, root, None, None)
            recorded, _, _, _, safe = runner.progress(public, private, plan)
            self.assertFalse(safe)
            self.assertEqual(recorded["a"]["status"], "ADMISSION_DENIED")

    def test_one_admission_denial_does_not_consume_entire_warm_group(self):
        warmup = {"attempt_id": "warmup", "clip_id": CLIP, "condition": "quiet/warm", "warmup": True,
                  "wer_primary": False}
        measure = {**warmup, "attempt_id": "first", "warmup": False, "wer_primary": True}
        part = {"session_id": "part-00001", "attempts": [warmup, measure, {**measure, "attempt_id": "pending"}]}
        def collector():
            thread = Mock()
            thread.is_alive.return_value = False
            return SimpleNamespace(thread=thread, stop=threading.Event(), error=None, samples=1, live_samples=0, peaks={})
        safety, telemetry = collector(), collector()
        safety.baseline = baseline_rows
        manager = Mock()
        manager.request_characterization.return_value = SimpleNamespace(lease=None, reason="BLOCKED_INSUFFICIENT_HEADROOM")
        rows = []
        with (tempfile.TemporaryDirectory() as tmp, patch.object(runner, "SafetySampler", return_value=safety),
              patch.object(runner, "EvidenceSampler", return_value=telemetry),
              patch.object(lifecycle, "IsolatedWorker") as launch):
            paused, job = runner.run_session(part, {}, Path(tmp), Path(tmp),
                (Path("unused"), {}, {}, "a" * 64), manager, rows.append, io.BytesIO())
        self.assertTrue(paused and runner.boundary_safe(job))
        self.assertEqual([(row["attempt_id"], row["status"]) for row in rows], [("first", "ADMISSION_DENIED")])
        launch.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows benchmark metadata")
    def test_run_status_and_resume_complete_same_frozen_dry_schedule(self):
        attempts = [{"attempt_id": f"trial-{i}", "clip_id": CLIP, "condition": "quiet/process-cold",
                     "warmup": False, "wer_primary": False} for i in range(2)]
        sessions = [{"session_id": a["attempt_id"], "attempts": [a]} for a in attempts]
        dev = {"sha256": "development", "manifest": {"entries": []}}
        held = {"sha256": "heldout", "manifest": {"entries": []}}
        called = []
        def fake_part(session, _entries, _root, part, _contract, _manager, emit, _private):
            attempt = session["attempts"][0]
            called.append(attempt["attempt_id"])
            job = {"session_id": session["session_id"], "condition": attempt["condition"], "cleanup_verified": True,
                   "lease_released": True, "lease_within_deadline": True, "telemetry_samples": 1}
            runner.json_file(part / (session["session_id"] + "-job.json"), job)
            (part / (session["session_id"] + "-samples.jsonl")).write_bytes(b"{}\n")
            emit(runner.public_attempt(attempt, "DECODE_FAILED"))
            return False, job
        with tempfile.TemporaryDirectory() as tmp:
            owner = Path(tmp).resolve()
            evidence = owner / "evidence"
            evidence.mkdir()
            with (patch.object(runner, "EVIDENCE", evidence), patch.object(runner, "source_hashes", return_value={}),
                  patch.object(runner, "model_contract", return_value=(Path("unused"), {}, {}, "fingerprint")),
                  patch.object(corpus, "load_corpus", return_value=(dev, held)),
                  patch.object(runner, "schedule", return_value=sessions),
                  patch.object(runner, "run_session", side_effect=fake_part),
                  patch("sys.stdout", new_callable=io.StringIO) as output):
                self.assertEqual(runner.run(owner, "fingerprint", max_sessions=1), 2)
                path = next(evidence.iterdir())
                plan_bytes = (path / "plan.json").read_bytes()
                self.assertFalse((path / "run-seal.json").exists())
                self.assertEqual(runner.status(owner, path.name), 0)
                self.assertIn('"pending_measured": 1', output.getvalue())
                self.assertEqual(runner.run(owner, "fingerprint", run_id=path.name), 0)
                self.assertEqual((path / "plan.json").read_bytes(), plan_bytes)
                self.assertTrue((path / "run-seal.json").is_file())
                self.assertEqual(called, ["trial-0", "trial-1"])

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
        for cleanup, cutoff in ((True, False), (False, False), (True, True)):
            with self.subTest(cleanup=cleanup, cutoff=cutoff), tempfile.TemporaryDirectory() as tmp:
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
                leases = []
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
                    leases.append(characterization)
                    return w
                def read_clip(*_):
                    if cutoff:
                        leases[0].work_deadline = time.monotonic() + runner.STAGE_AND_DECODE_S - 1
                    return PCM
                session = {"session_id": "quiet-warm-test", "attempts": [
                    {"attempt_id": f"t{i}", "clip_id": CLIP, "condition": "quiet/warm", "warmup": False,
                     "wer_primary": i == 0} for i in range(2)]}
                entry = {"clip_id": CLIP, "split": "heldout", "pcm_sha256": corpus.sha(PCM)}
                rows, private = [], io.BytesIO()
                with (patch.object(runner, "SafetySampler", return_value=safety),
                      patch.object(runner, "EvidenceSampler", return_value=telemetry),
                      patch.object(runner, "Watchdog", return_value=watchdog),
                      patch.object(lifecycle, "IsolatedWorker", side_effect=fake_worker),
                      patch.object(corpus, "read_clip", side_effect=read_clip),
                      patch.object(whisper, "requested", return_value=(config, {}))):
                    halted, job = runner.run_session(session, {CLIP: entry}, Path(tmp), Path(tmp),
                        (Path("unused"), config, {}, requested), manager, rows.append, private)
                self.assertEqual([row["status"] for row in rows], [] if cutoff else ["OK", "OK"])
                captured[0].load_model.assert_called_once()
                self.assertEqual(captured[0].transcribe_audio.call_count, 0 if cutoff else 2)
                self.assertEqual(halted, not cleanup)
                self.assertEqual(job["lease_released"], cleanup)
                self.assertEqual(manager.active_lease_count, int(not cleanup))
                if cutoff:
                    self.assertEqual(job["remaining_reason"], "LEASE_WINDOW_TOO_SHORT")
                    self.assertEqual(private.getvalue(), b"")
                else:
                    self.assertIn(b"private fake words", private.getvalue())
                self.assertNotIn("private fake words", json.dumps([rows, job]))


if __name__ == "__main__":
    unittest.main()
