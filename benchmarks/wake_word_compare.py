"""Compare offline wake decoders against sealed Windows PCM cohorts."""

import argparse
from hashlib import file_digest, sha1, sha256
import json
import os
from pathlib import Path
from math import sqrt
from random import Random
import re
from statistics import median
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic, perf_counter, process_time, sleep
import wave

import psutil

from core.desktop_wake import local_wake_model
from core.resource_manager import MemoryPressure, ResourceManager
from core.wake_word import WAKE_PHRASES, keyword_recognizer


RATE, BLOCK = 16000, 1600
CONTINUOUS_NEGATIVES = frozenset({"indian-english", "conversation", "gaming", "media", "self-tts"})
SHORT_VARIANTS = frozenset({"clean", "noise", "natural", "media-bed", "playback-bed"})
REARM_FRAMES = RATE * 2
MAX_CONTINUOUS_SECONDS = 180
RESERVE_MIB = ResourceManager._ENTER_MIB[MemoryPressure.CRITICAL]
TRIAL_COMMIT_MIB = 1536
PHRASES = (
    *[(phrase, True) for phrase in WAKE_PHRASES],
    ("Hey Travis", False), ("Okay Travis", False), ("Jervis Street", False),
    ("The office is quiet today", False), ("We'll meet after lunch", False),
    ("Show the pytest failure", False), ("That jar is empty", False),
    ("Did you see Jarvis yesterday?", False), ("I named the project Jarvis last week", False),
    ("Okay, the garden is ready", False), ("Hey, can you hear me?", False),
    ("Harvest", False), ("Just checking my calendar", False), ("", False),
)


def prepare(destination):
    destination.mkdir(parents=True, exist_ok=False)
    from core.conversation_ports import write_windows_speech

    prompts = [{"id": f"p{index:02}", "text": text, "wake": wake}
               for index, (text, wake) in enumerate(PHRASES)]
    (destination / "prompts.json").write_text(json.dumps(prompts), encoding="utf-8")
    clips = []
    for index, item in enumerate(prompts):
        data = bytes(RATE * 2)
        if item["text"]:
            path = destination / f"{item['id']}.wav"
            write_windows_speech(item["text"], path, female_only=True)
            with wave.open(str(path), "rb") as audio:
                if (audio.getsampwidth(), audio.getnchannels()) != (2, 1):
                    raise ValueError("Unexpected synthetic audio format.")
                frames = audio.readframes(audio.getnframes())
                data = resample_pcm(frames, audio.getframerate(), RATE)
        data = data[:4 * RATE * 2]
        for variant in ("clean", "noise"):
            samples = data
            if variant == "noise":
                noise = Random(73001 + index)
                samples = b"".join(struct.pack("<h", max(-32768, min(32767, x + noise.randrange(-140, 141))))
                                   for (x,) in struct.iter_unpack("<h", data))
            # Identical framing and padding for every backend.
            samples = bytes(RATE) + samples + bytes(2 * RATE)
            samples += bytes((-len(samples)) % (2 * BLOCK))
            name = f"{item['id']}-{variant}.pcm"
            (destination / name).write_bytes(samples)
            clips.append({"file": name, "wake": item["wake"], "variant": variant,
                          "sha256": sha256(samples).hexdigest(), "seconds": len(samples) / (RATE * 2)})
    (destination / "corpus.json").write_text(json.dumps(clips, indent=2), encoding="utf-8")


def resample_pcm(pcm, source_rate, output_rate):
    samples = [row[0] for row in struct.iter_unpack("<h", pcm)]
    output = bytearray()
    for i in range(len(samples) * output_rate // source_rate):
        index, fraction = divmod(i * source_rate, output_rate)
        end = samples[min(index + 1, len(samples) - 1)]
        sample = samples[index] + (end - samples[index]) * fraction // output_rate
        output.extend(struct.pack("<h", sample))
    return bytes(output)


def load_clips(root):
    rows = json.loads((root / "corpus.json").read_bytes())
    if not 1 <= len(rows) <= 120:
        raise ValueError("Cohort exceeds the benchmark limits.")
    for item in rows:
        name = item["file"]
        variant = item["variant"]
        continuous = variant in CONTINUOUS_NEGATIVES
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,32}\.pcm", name) or type(item["wake"]) is not bool
                or (not continuous and variant not in SHORT_VARIANTS)
                or (continuous and item["wake"])):
            raise ValueError("Expected a PCM fixture in the cohort directory.")
        limit = (MAX_CONTINUOUS_SECONDS if continuous else 6) * RATE * 2
        with (root / name).open("rb") as file:
            pcm = file.read(limit + 1)
        if (not pcm or len(pcm) > limit or len(pcm) % (2 * BLOCK)
                or sha256(pcm).hexdigest() != item["sha256"]):
            raise ValueError("PCM fixture hash or bounds did not match.")
        yield {"file": name, "wake": item["wake"], "variant": item["variant"], "sha256": item["sha256"],
               "seconds": len(pcm) / (RATE * 2)}, pcm


def pack_negatives(destination, sources):
    """Seal bounded, already authorized WAV clips without retaining source paths."""
    rows = []
    destination.mkdir(parents=True, exist_ok=False)
    for index, source in enumerate(sources):
        category, separator, filename = source.partition("=")
        if not separator or category not in CONTINUOUS_NEGATIVES:
            raise ValueError("Use a known negative category and a WAV path.")
        with wave.open(filename, "rb") as audio:
            if (audio.getframerate(), audio.getsampwidth(), audio.getnchannels()) != (RATE, 2, 1):
                raise ValueError("Expected 16 kHz mono PCM16.")
            if not 0 < audio.getnframes() <= RATE * MAX_CONTINUOUS_SECONDS:
                raise ValueError("Negative recording exceeds the configured clip limit.")
            pcm = audio.readframes(audio.getnframes())
            if len(pcm) != 2 * audio.getnframes():
                raise ValueError("Negative recording is incomplete.")
        pcm += bytes((-len(pcm)) % (2 * BLOCK))
        name = f"negative-{index:03}.pcm"
        (destination / name).write_bytes(pcm)
        rows.append({"file": name, "wake": False, "variant": category,
                     "sha256": sha256(pcm).hexdigest(), "seconds": len(pcm) / (2 * RATE)})
    (destination / "corpus.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")


def read_pcm_wav(source, limit):
    with wave.open(source, "rb") as audio:
        if (audio.getframerate(), audio.getsampwidth(), audio.getnchannels()) != (RATE, 2, 1):
            raise ValueError("Expected 16 kHz mono PCM16.")
        frames = audio.getnframes()
        if not 0 < frames <= RATE * limit:
            raise ValueError("Recording exceeds the configured clip limit.")
        pcm = audio.readframes(frames)
    if len(pcm) != 2 * frames:
        raise ValueError("Recording is incomplete.")
    return pcm


def overlap(pcm, bed, index):
    """Mix at 0 dB RMS over the complete clip, without saturating PCM."""
    begin = (index * 2 * RATE) % (len(bed) - len(pcm) + 2)
    speech = [x for (x,) in struct.iter_unpack("<h", pcm)]
    background = [x for (x,) in struct.iter_unpack("<h", bed[begin:begin + len(pcm)])]
    noise_power = sum(x*x for x in background)
    if not noise_power:
        return pcm
    gain = sqrt(sum(x*x for x in speech) / noise_power)
    mixed = [x + gain*y for x, y in zip(speech, background, strict=True)]
    limiter = 32767 / max(32767, max(map(abs, mixed)))
    return struct.pack(f"<{len(mixed)}h", *(round(limiter*x) for x in mixed))


def pack_natural(destination, sources, media, playback):
    """Seal natural positive clips and fixed media/playback overlays for replay."""
    from io import BytesIO

    entries = json.loads((sources / "source.json").read_bytes())
    if not 1 <= len(entries) <= 40:
        raise ValueError("Expected 1–40 public positive clips.")
    beds = {"media-bed": read_pcm_wav(str(media), 180), "playback-bed": read_pcm_wav(str(playback), 180)}
    if any(len(pcm) < 12 * RATE for pcm in beds.values()):
        raise ValueError("Each overlay needs at least six seconds of audio.")
    destination.mkdir(parents=True, exist_ok=False)
    rows = []
    for index, source in enumerate(entries):
        name = Path(source["path"]).name
        if not re.fullmatch(r"[0-9a-f-]{36}\.wav", name):
            raise ValueError("Expected a public benchmark WAV identifier.")
        with (sources / name).open("rb") as stream:
            blob = stream.read(352_001)
        if len(blob) > 352_000 or sha1(f"blob {len(blob)}\0".encode() + blob).hexdigest() != source["sha"]:
            raise ValueError("Public clip failed its Git blob identity check.")
        voice = read_pcm_wav(BytesIO(blob), 4)
        clip = bytes(RATE) + voice + bytes(2 * RATE)
        clip += bytes((-len(clip)) % (2 * BLOCK))
        for variant in ("natural", *beds):
            pcm = clip if variant == "natural" else overlap(clip, beds[variant], index)
            filename = f"human-{index:02}-{variant}.pcm"
            (destination / filename).write_bytes(pcm)
            rows.append({"file": filename, "wake": True, "variant": variant, "sha256": sha256(pcm).hexdigest()})
    (destination / "corpus.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")


class VoskProbe:
    def __init__(self, root):
        from vosk import Model, SetLogLevel

        SetLogLevel(-1)
        self.model = Model(model_path=str(root))

    def reset(self):
        self.rec = keyword_recognizer(self.model, WAKE_PHRASES)

    def accept(self, chunk):
        ready = self.rec.AcceptWaveform(chunk)
        return json.loads(self.rec.Result() if ready else self.rec.PartialResult()).get(
            "text" if ready else "partial", "").strip() in WAKE_PHRASES


class PocketSphinxProbe:
    def __init__(self, root, threshold=1e-30):
        sys.path.insert(0, str(root))
        from pocketsphinx import Decoder

        self.decoder = Decoder(lm=None, keyphrase="jarvis", kws_threshold=threshold, loglevel="ERROR")
        self.started = False

    def reset(self):
        if self.started:
            self.decoder.end_utt()
        self.decoder.start_utt()
        self.started = True

    def accept(self, chunk):
        self.decoder.process_raw(chunk, False, False)
        result = self.decoder.hyp()
        return bool(result and result.hypstr.strip() == "jarvis")


class SherpaProbe:
    def __init__(self, root):
        sys.path.insert(0, str(root))
        from sentencepiece import SentencePieceProcessor
        from sherpa_onnx import KeywordSpotter, __version__

        stem = "epoch-12-avg-2-chunk-16-left-64"
        assets = {
            "tokens": root / "tokens.txt", "tokenizer": root / "bpe.model",
            "encoder": root / f"encoder-{stem}.int8.onnx", "decoder": root / f"decoder-{stem}.onnx",
            "joiner": root / f"joiner-{stem}.int8.onnx",
        }
        digests = {}
        for name, path in assets.items():
            with path.open("rb") as source:
                digests[name] = file_digest(source, "sha256").hexdigest()
        self.identity = {"runtime_version": __version__, "asset_sha256": digests}
        tokenizer = SentencePieceProcessor(model_file=str(assets["tokenizer"]))
        lines = []
        for phrase in WAKE_PHRASES:
            pieces = tokenizer.encode(phrase.upper(), out_type=str)
            lines.append(" ".join(pieces) + f" @{phrase.replace(' ', '_')}")
        with TemporaryDirectory(prefix="mk37-sherpa-keywords-") as directory:
            keywords = Path(directory) / "keywords.txt"
            keywords.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.spotter = KeywordSpotter(
                tokens=str(assets["tokens"]), encoder=str(assets["encoder"]),
                decoder=str(assets["decoder"]), joiner=str(assets["joiner"]),
                num_threads=1, provider="cpu", keywords_file=str(keywords), num_trailing_blanks=1,
            )

    def reset(self):
        self.stream = self.spotter.create_stream()

    def accept(self, chunk):
        # PCM16 divided by 32768 is exact in float32. The native binding takes
        # a float vector, so importing an array runtime here adds no payload value.
        samples = [value / 32768. for (value,) in struct.iter_unpack("<h", chunk)]
        self.stream.accept_waveform(RATE, samples)
        while self.spotter.is_ready(self.stream):
            self.spotter.decode_streams([self.stream])
            if self.spotter.get_result(self.stream):
                return True
        return False


def replay(probe, pcm, *, continuous=False):
    activations = []
    blocked_until = 0
    for offset in range(0, len(pcm), BLOCK * 2):
        if offset < blocked_until:
            continue
        if probe.accept(pcm[offset:offset + BLOCK * 2]):
            activations.append((offset // 2 + BLOCK) / RATE)
            if not continuous:
                break
            probe.reset()
            blocked_until = offset + 2 * (BLOCK + REARM_FRAMES)
    return activations


def resource(proc):
    memory = proc.memory_info()
    return {"rss_bytes": memory.rss, "private_bytes": memory.private, "threads": proc.num_threads()}


def virtual_memory_summary():
    """Aggregate this disposable Windows worker's virtual regions without addresses."""
    import ctypes
    from ctypes import wintypes

    class MemoryBasicInformation(ctypes.Structure):
        _fields_ = [("base", ctypes.c_void_p), ("allocation_base", ctypes.c_void_p),
                    ("allocation_protect", wintypes.DWORD), ("partition_id", wintypes.WORD),
                    ("region_size", ctypes.c_size_t), ("state", wintypes.DWORD),
                    ("protect", wintypes.DWORD), ("kind", wintypes.DWORD)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    query = api.VirtualQuery
    query.argtypes = [ctypes.c_void_p, ctypes.POINTER(MemoryBasicInformation), ctypes.c_size_t]
    query.restype = ctypes.c_size_t
    info = MemoryBasicInformation()
    address, regions = 0, 0
    totals = {"private_committed_bytes": 0, "mapped_committed_bytes": 0,
              "image_committed_bytes": 0, "reserved_bytes": 0}
    allocations = {}
    while True:
        ctypes.set_last_error(0)
        if not query(ctypes.c_void_p(address), ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            if error not in (0, 87):  # ERROR_INVALID_PARAMETER at the end of user space.
                raise OSError(error, "VirtualQuery failed before completing the region scan")
            break
        size = int(info.region_size)
        base = int(info.base or 0)
        if not size or base + size <= address:
            raise RuntimeError("VirtualQuery did not advance")
        if info.state == 0x1000:  # MEM_COMMIT
            if info.kind == 0x20000:  # MEM_PRIVATE
                totals["private_committed_bytes"] += size
                key = int(info.allocation_base or 0)
                allocations[key] = allocations.get(key, 0) + size
            elif info.kind == 0x40000:
                totals["mapped_committed_bytes"] += size
            elif info.kind == 0x1000000:
                totals["image_committed_bytes"] += size
        elif info.state == 0x2000:  # MEM_RESERVE
            totals["reserved_bytes"] += size
        address = base + size
        regions += 1
        if regions > 100_000:
            raise RuntimeError("VirtualQuery region bound exceeded")
    totals["regions"] = regions
    totals["largest_private_allocations_bytes"] = sorted(allocations.values(), reverse=True)[:10]
    return totals


def evaluate(corpus, engine, model):
    proc = psutil.Process()
    baselines = {"before": resource(proc)}
    start = perf_counter()
    if engine == "vosk-heap-reclaim":
        return evaluate_vosk_heap_reclaim(model, proc, baselines, start)
    if engine.startswith("vosk"):
        probe = VoskProbe(model)
    elif engine == "sherpa":
        probe = SherpaProbe(model)
    else:
        thresholds = {"pocketsphinx": 1e-30, "pocketsphinx-25": 1e-25, "pocketsphinx-20": 1e-20}
        probe = PocketSphinxProbe(model, thresholds[engine])
    initialization = perf_counter() - start
    baselines["loaded"] = resource(proc)
    rows = []
    cpu_start = process_time()
    for spec, pcm in load_clips(corpus):
        if engine == "vosk-reuse" and rows:
            probe.rec.Reset()
        else:
            probe.reset()
        start = perf_counter()
        activations = replay(probe, pcm, continuous=spec["variant"] in CONTINUOUS_NEGATIVES)
        rows.append({**spec, "activation": bool(activations), "activation_times_s": activations,
                     "audio_time_s": activations[0] if activations else None,
                     "decode_ms": round((perf_counter() - start) * 1000, 3), **resource(proc)})
    cpu = process_time() - cpu_start
    identity = probe.identity if engine == "sherpa" else None
    del probe
    baselines["after_release"] = resource(proc)
    return {"status": "MEASURED", "engine": engine, "model_identity": identity, "pid": proc.pid,
            "init_ms": round(initialization * 1000, 2), "cpu_seconds": cpu, "memory": baselines, "rows": rows}


def evaluate_vosk_heap_reclaim(model, proc, baselines, start):
    """Isolated diagnostic only: compare retained memory after freeing Vosk."""
    import ctypes
    import gc

    probe = VoskProbe(model)
    probe.reset()
    baselines["loaded"] = resource(proc)
    virtual_loaded = virtual_memory_summary()
    initialization = perf_counter() - start
    del probe
    gc.collect()
    baselines["after_release"] = resource(proc)
    virtual_released = virtual_memory_summary()
    libc = ctypes.CDLL("msvcrt")
    heapmin = libc._heapmin
    heapmin.argtypes, heapmin.restype = [], ctypes.c_int
    began = perf_counter()
    heapmin_result = heapmin()
    baselines["after_heapmin"] = resource(proc)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetProcessHeap.argtypes, kernel.GetProcessHeap.restype = [], ctypes.c_void_p
    kernel.HeapCompact.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.HeapCompact.restype = ctypes.c_size_t
    heap = kernel.GetProcessHeap()
    if not heap:
        raise OSError(ctypes.get_last_error(), "GetProcessHeap failed")
    ctypes.set_last_error(0)
    largest_free = kernel.HeapCompact(heap, 0)
    error = ctypes.get_last_error()
    baselines["after_compact"] = resource(proc)
    return {"status": "MEASURED", "engine": "vosk-heap-reclaim", "pid": proc.pid,
            "init_ms": round(initialization*1000, 2), "memory": baselines, "rows": [],
            "heapmin_result": heapmin_result, "heap_compact_largest_free_bytes": largest_free,
            "heap_compact_last_error": error, "reclaim_ms": round((perf_counter()-began)*1000, 2),
            "virtual_memory": {"loaded": virtual_loaded, "after_release": virtual_released},
            "scope": "Disposable worker after model release; not continuous wake or live application."}


def safe_to_start(cap_mib=TRIAL_COMMIT_MIB):
    sample = ResourceManager().sample()
    commit = sample.commit_headroom_bytes
    return (sample, sample.available_mib >= RESERVE_MIB + 256
            and commit is not None and commit >= (RESERVE_MIB + cap_mib) * 2**20)


def isolated(corpus, engine, model, cap_mib=TRIAL_COMMIT_MIB):
    # Benchmark-only, no audio pipes. The existing Job Object code owns process
    # creation and supplies independent kill-on-close and a commit limit.
    from core.isolated_worker.containment import LaunchGuard, _read_limits, launch

    with TemporaryDirectory(prefix="mk37-wake-worker-") as directory:
        result_path = Path(directory) / "result.json"
        ready = Path(directory) / "ready.json"
        root = Path(__file__).resolve().parents[1]
        deadline = monotonic() + 90.
        command = ["-B", "-m", "benchmarks.wake_word_compare", "_child", str(corpus),
                   str(model), str(result_path), str(ready), engine]
        job = launch(sys.executable, command, root, LaunchGuard(deadline), commit_cap=cap_mib * 2**20)
        ready_payload = None
        pressure = ResourceManager()
        result = {"status": "WORKER_TIMEOUT", "engine": engine}
        try:
            while monotonic() < deadline:
                if ready_payload is None and ready.is_file():
                    ready_payload = json.loads(ready.read_bytes())
                    job.verify_worker(ready_payload["pid"], sys._base_executable)
                    job.track_inventory(deadline)
                    result_path.with_suffix(".go").touch()
                if job.root.ended():
                    result = (json.loads(result_path.read_bytes()) if result_path.is_file()
                              else {"status": "WORKER_FAILED", "engine": engine, "exit": job.root.exit_code()})
                    if result["status"] != "MEASURED" and all(p.ended() for p in job.processes.values()):
                        raw = job.api.read(job.stderr.value, 4096).decode("utf-8", "replace")
                        for private in (root, Path.home(), directory):
                            raw = re.sub(re.escape(str(private)), "<local path>", raw, flags=re.I)
                        result["diagnostics"] = raw.strip()
                    break
                sample = pressure.sample()
                if (sample.available_mib < RESERVE_MIB or sample.commit_headroom_bytes is None
                        or sample.commit_headroom_bytes < RESERVE_MIB * 2**20):
                    result = {"status": "REVOKED_PRESSURE", "physical_mib": sample.available_mib,
                              "commit_headroom_bytes": sample.commit_headroom_bytes}
                    break
                sleep(.1)
        finally:
            native_policy = {"mode": job.mode, "commit_cap_bytes": job.commit_cap, "verified_worker": job.worker is not None}
            try:
                native_policy["native_peak_job_commit_bytes"] = _read_limits(job.api, job.job.value)[0].peak_job_mem
            finally:
                try:
                    job.job.close()
                    until = monotonic() + 5.
                    cleanup = [process.ended(until) for process in job.processes.values()]
                finally:
                    for handle in (job.stdin, job.stdout, job.stderr, *(p.handle for p in job.processes.values())):
                        handle.close()
        result["containment"] = {**native_policy, "all_owned_processes_exited": all(cleanup)}
        return result


def summarize(result):
    rows = result.get("rows", [])
    if not rows:
        return
    positives, negatives = ([row for row in rows if row["wake"] is wanted] for wanted in (True, False))
    latencies = [row["audio_time_s"] for row in positives if row["activation"]]
    result["summary"] = {
        "detected": len(latencies), "positive_clips": len(positives),
        "false_activations": sum(len(row["activation_times_s"]) for row in negatives),
        "negative_clips_triggered": sum(row["activation"] for row in negatives), "negative_clips": len(negatives),
        "negative_audio_seconds": sum(row["seconds"] for row in negatives),
        "median_detection_from_clip_start_s": median(latencies) if latencies else None,
        "median_decode_ms": median(row["decode_ms"] for row in rows),
        "peak_private_bytes": max(row["private_bytes"] for row in rows),
        "peak_rss_bytes": max(row["rss_bytes"] for row in rows),
    }
    continuous = {}
    for category in sorted(CONTINUOUS_NEGATIVES):
        subset = [row for row in negatives if row.get("variant") == category]
        if not subset:
            continue
        exposure = sum(row["seconds"] for row in subset)
        hits = sum(len(row["activation_times_s"]) for row in subset)
        continuous[category] = {"audio_seconds": exposure, "false_activations": hits,
                                "observed_false_activations_per_hour": hits * 3600. / exposure}
    if continuous:
        result["continuous_negatives"] = continuous


def microphone_handoff():
    """Exercise the shared lock and sequential real input streams without retaining PCM."""
    import sounddevice

    audio = sounddevice
    device = audio.query_devices(None, kind="input")
    if any(name in device["name"].casefold() for name in ("loopback", "stereo mix", "what u hear")):
        raise ValueError("A non-loopback Windows microphone is required.")
    audio.check_input_settings(samplerate=RATE, channels=1, dtype="int16")
    microphone = Lock()

    def open_for_frame():
        valid = Event()

        def check(buffer, frames, _when, status):
            if not status and len(buffer) == frames * 2:
                valid.set()

        with microphone, audio.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                              blocksize=BLOCK, callback=check):
            if not valid.wait(4.):
                raise TimeoutError("No valid captured PCM block.")
            first = perf_counter()
        return first, perf_counter()

    rows = []
    for _ in range(3):
        _, closed = open_for_frame()
        capture, _ = open_for_frame()
        rows.append(round((capture - closed) * 1000., 2))
    return {"status": "MEASURED", "close_to_next_valid_pcm_ms": rows, "median_ms": median(rows),
            "host_api": audio.query_hostapis(device["hostapi"])["name"], "audio_retained": False}


def main():
    if len(sys.argv) == 11 and sys.argv[1] == "_child" and sys.argv[7] == "--pipe-handles":
        corpus, model, output, ready = (Path(value) for value in sys.argv[2:6])
        # The accepted launcher passes a minimal environment. Vosk computes
        # default cache paths at import even when it receives an absolute model.
        os.environ["USERPROFILE"] = str(output.parent)
        os.environ["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
        temporary = ready.with_suffix(".tmp")
        temporary.write_text(json.dumps({"pid": psutil.Process().pid}), encoding="utf-8")
        temporary.replace(ready)
        deadline = monotonic() + 10.
        while not output.with_suffix(".go").is_file():
            if monotonic() >= deadline:
                return 2
            sleep(.025)
        output.write_text(json.dumps(evaluate(corpus, sys.argv[6], model)), encoding="utf-8")
        return 0

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "vosk", "vosk-reuse", "isolated-vosk", "vosk-heap-reclaim", "pocketsphinx",
                                         "pocketsphinx-25", "pocketsphinx-20", "sherpa", "handoff", "pack-negatives", "pack-natural"))
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--packages", type=Path)
    parser.add_argument("--cap-mib", type=int, default=TRIAL_COMMIT_MIB)
    parser.add_argument("--negative", action="append", default=[], metavar="CATEGORY=WAV")
    parser.add_argument("--natural-sources", type=Path)
    parser.add_argument("--overlay-media", type=Path)
    parser.add_argument("--overlay-playback", type=Path)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    if (not 32 <= options.cap_mib <= TRIAL_COMMIT_MIB
            or (options.mode in ("vosk", "vosk-reuse") and options.cap_mib != TRIAL_COMMIT_MIB)):
        parser.error("Pass a contained trial cap from 32 to 1536 MiB. Direct Vosk has no experimental job cap.")
    if options.mode == "prepare":
        prepare(options.corpus.resolve())
        return 0
    if options.mode == "pack-negatives":
        if not 1 <= len(options.negative) <= 12:
            parser.error("Supply 1–12 local negative recordings per cohort.")
        pack_negatives(options.corpus, options.negative)
        return 0
    if options.mode == "pack-natural":
        if not all((options.natural_sources, options.overlay_media, options.overlay_playback)):
            parser.error("Natural packing requires the public sources and both overlay WAV files.")
        pack_natural(options.corpus, options.natural_sources, options.overlay_media, options.overlay_playback)
        return 0
    if options.output is None:
        parser.error("Comparison requires --output.")
    if options.mode == "handoff":
        result = microphone_handoff()
        with options.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
        print(json.dumps(result))
        return 0
    model = (options.packages if options.mode == "sherpa" or options.mode.startswith("pocketsphinx")
             else local_wake_model())
    if model is None:
        parser.error("The selected model or benchmark packages are unavailable.")
    sample, allowed = safe_to_start(options.cap_mib)
    result = {"status": "BLOCKED_HEADROOM"}
    if allowed:
        result = (evaluate(options.corpus, options.mode, model) if options.mode in ("vosk", "vosk-reuse")
                  else isolated(options.corpus.resolve(), "vosk" if options.mode == "isolated-vosk" else options.mode,
                                model.resolve(), options.cap_mib))
    result["starting_headroom"] = {"available_mib": sample.available_mib,
                                   "commit_headroom_bytes": sample.commit_headroom_bytes}
    summarize(result)
    with options.output.open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2)
    print(json.dumps({"status": result["status"], "summary": result.get("summary"),
                      "containment": result.get("containment")}))
    return int(result["status"] != "MEASURED" or not result.get("containment", {}).get("all_owned_processes_exited", True))


if __name__ == "__main__":
    raise SystemExit(main())
