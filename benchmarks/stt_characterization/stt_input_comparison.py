"""Two development-only input checks using the existing confirmation runner."""

import math
import struct
from uuid import uuid4

from benchmarks.stt_characterization import run_stt_confirmation as stt
from benchmarks.stt_characterization.run_microphone_comparison import capture_with_ready, print_measurements


BASELINE_RUN = "stt-confirmation-cde11f8fca23"
BASELINE_RESULT_SHA256 = "b7db4334ec72986bba6c3fff67284b54f7501de7191d2e5527efb022604ce598"


def gain_only(pcm, speech):
    samples = [sample for (sample,) in struct.iter_unpack("<h", pcm)]
    first, last = speech

    def rms(values):
        return math.sqrt(sum(v * v for v in values[first:last]) / (last - first))

    def dbfs(level):
        return round(20 * math.log10(level / 32768), 2)

    peak = max(map(abs, samples))
    original_rms = rms(samples)
    peak_limit = math.floor(32768 * 10 ** (-3 / 20))
    gain = min(32768 * 10 ** (-26 / 20) / original_rms, peak_limit / peak)
    if gain <= 1:
        raise ValueError("Reviewed pTron take has no positive gain under the diagnostic limits.")
    adjusted = [round(v * gain) for v in samples]
    adjusted_peak = max(map(abs, adjusted))
    if adjusted_peak > peak_limit:
        raise ValueError("Gain exceeds the diagnostic peak ceiling.")
    return struct.pack(f"<{len(adjusted)}h", *adjusted), {
        "gain_db": round(20 * math.log10(gain), 2), "speech_rms_before_dbfs": dbfs(original_rms),
        "speech_rms_after_dbfs": dbfs(rms(adjusted)), "peak_before_dbfs": dbfs(peak),
        "peak_after_dbfs": dbfs(adjusted_peak),
    }


def record_realtek(directory):
    import sounddevice as sd
    import winsound

    devices = {i: info for i, info in enumerate(sd.query_devices()) if info["max_input_channels"] >= 1
               and all(part in info["name"].casefold() for part in ("realtek", "mic"))}
    if not devices:
        raise stt.runner.Blocked("No built-in Realtek microphone is listed.")
    apis = {i: sd.query_hostapis(info["hostapi"])["name"] for i, info in devices.items()}
    for i, info in devices.items():
        print(f"{i:2}  {info['name']} ({apis[i]})")
    selection = input("Select the built-in Realtek microphone to record one take (Q cancels): ").strip()
    if selection.casefold() == "q":
        raise stt.runner.Blocked("Realtek recording cancelled.")
    if not selection.isdecimal() or int(selection) not in devices:
        raise ValueError("Select a listed Realtek microphone.")
    index = int(selection)
    try:
        sd.check_input_settings(device=index, samplerate=stt.corpus.wire.PCM_RATE, channels=1, dtype="int16")
        pcm, timing = capture_with_ready(index, sd, stt.REFERENCE, tell=lambda line: print(line, flush=True))
    except sd.PortAudioError as exc:
        raise ValueError(f"Realtek capture failed: {exc}") from exc
    wav = stt.corpus.wav_bytes(pcm)
    path = directory / "realtek-original.wav"
    with path.open("xb") as stream:
        stream.write(wav)
    print_measurements(pcm, timing)
    try:
        winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    except RuntimeError:
        print(f"Open the saved WAV for local playback at {path}")
    _, entry, recording = stt.inspect_audio(wav, path.name, {
        "name": devices[index]["name"], "selection_index": index, "host_api": apis[index],
    })
    return wav, entry, {**recording, "capture_timing": timing}


def compare(path, original_wav, recording, contract):
    if contract[3] != stt.APPROVED_MODEL:
        raise ValueError("Current model or decoding identity differs from the approved pilot fingerprint.")
    baseline_path = path.parent / BASELINE_RUN / "result.json"
    if stt.runner.file_hash(baseline_path) != BASELINE_RESULT_SHA256:
        raise ValueError("The saved pTron result differs from the reviewed baseline.")
    baseline = stt.corpus.read_json(baseline_path)
    if baseline["attempts"][0]["clip_id"] != recording["clip_id"]:
        raise ValueError("The saved pTron result references a different recording.")
    pcm, _, _ = stt.inspect_audio(original_wav, path.name, recording["device"])
    adjusted, levels = gain_only(pcm, recording["speech_frames"])
    wav = stt.corpus.wav_bytes(adjusted)
    _, entry, adjusted_record = stt.inspect_audio(wav, "ptron-gain-in-memory", recording["device"])
    adjusted_record.update(levels, original_pcm_sha256=recording["pcm_sha256"])

    directory = path.parent / ("stt-comparison-" + uuid4().hex[:12])
    directory.mkdir()
    print(f"Private comparison evidence: {directory}")
    rows = {"ptron_original": baseline}
    for name in ("ptron-gain", "realtek"):
        if name == "realtek":
            try:
                wav, entry, adjusted_record = record_realtek(directory)
            except (ValueError, stt.runner.Blocked) as exc:
                rows[name] = {"status": "BLOCKED", "reason": str(exc)}
                break
        result = stt.run_take(directory / name, wav, entry, adjusted_record, contract, show_hypothesis=True)
        rows[name] = result
        if result["status"] != "COMPLETE":
            break
        if result["observed_model"] != baseline["observed_model"]:
            rows[name] = {**result, "status": "CONFIGURATION_MISMATCH"}
            break
    stt.runner.json_file(directory / "comparison.json", {"baseline_run": BASELINE_RUN, "results": rows})
    for name, row in rows.items():
        recognition = row.get("recognition")
        score = f"WER {recognition['wer']:.2%}" if recognition else row.get("reason", "No score")
        print(f"{name:15} {row['status']}  {score}")
    complete = len(rows) == 3 and all(row["status"] == "COMPLETE" for row in rows.values())
    return 0 if complete else 2
