"""Compare two microphones locally without writing to the speech corpus."""

import math
import os
from pathlib import Path
import struct
from uuid import uuid4

from benchmarks.stt_characterization import checkpoint2_corpus as corpus
from benchmarks.stt_characterization.run_smoke import exclusive_smoke


from core.microphone_capture import LEAD_FRAMES, RATE, capture_with_ready as _capture


def capture_with_ready(device, audio, sentence, *, automatic=False, speech_detector=None, **options):
    if automatic and speech_detector is None:
        speech_detector = _comparison_speech_detector
        options.setdefault("silence_timeout", 4.)
    return _capture(device, audio, sentence, automatic=automatic, speech_detector=speech_detector, **options)


def _comparison_speech_detector(pcm, cue_frame):
    bounds = corpus.estimate_speech_boundaries(pcm)
    return bounds if bounds and bounds[1] > cue_frame else None


def print_measurements(pcm, timing, *, tell=print):
    def dbfs(amplitude):
        return f"{20 * math.log10(amplitude / 32768):.2f} dBFS" if amplitude else "-inf dBFS"

    samples = [sample for (sample,) in struct.iter_unpack("<h", pcm)]
    peak = max(map(abs, samples))
    clipped = sum(sample in (-32768, 32767) for sample in samples)
    tell(f"PCM {len(samples) / RATE:.3f} s | peak {peak} counts ({dbfs(peak)}) | rail samples {clipped}")
    speech = corpus.estimate_speech_boundaries(pcm)
    if speech is None:
        tell("Speech boundaries and speech RMS unavailable. Use playback to assess the take.")
    else:
        first, last = speech
        rms = math.sqrt(sum(sample * sample for sample in samples[first:last]) / (last - first))
        tell(f"Detected speech {first / RATE:.3f} to {last / RATE:.3f} s | speech RMS {dbfs(rms)}")
    started = timing["open_requested"]
    tell(f"Stream start +{timing['stream_started'] - started:.3f} s | "
         f"first PCM +{timing['first_pcm'] - started:.3f} s | "
         f"READY to SPEAK {timing['speak'] - timing['ready']:.3f} s | "
         f"stream closed +{timing['closed'] - started:.3f} s")
    tell(f"Audio buffered at SPEAK {timing['frames_at_speak'] / RATE:.3f} s (callback estimate)")


def main():
    import sounddevice as sd
    import winsound

    root = corpus.local_root(Path(os.environ["LOCALAPPDATA"]) / "JarvisMK37" / "MicrophoneComparison")
    sentence = corpus.FAST_TRACK_DEVELOPMENT[0][1]
    inputs = {i: info for i, info in enumerate(sd.query_devices()) if info["max_input_channels"] >= 1}
    with exclusive_smoke():
        for index, info in inputs.items():
            print(f"{index:2}  {info['name']} ({sd.query_hostapis(info['hostapi'])['name']})")
        print(f"Sentence for both takes: {sentence}")
        print("Use the same room and speaking level. Wait for SPEAK after each stream starts.")
        folder = root / uuid4().hex
        used = set()
        failed = False
        for label in ("Realtek", "pTron"):
            try:
                value = input(f"Enter the {label} microphone number to start (Q quits): ").strip()
                if value.casefold() == "q":
                    return 130
                device = int(value)
                if device not in inputs or device in used:
                    raise ValueError("Select a listed input that was not used for the other take.")
                used.add(device)
                sd.check_input_settings(device=device, samplerate=RATE, channels=1, dtype="int16")
                pcm, timing = capture_with_ready(device, sd, sentence, tell=lambda line: print(line, flush=True))
            except (ValueError, sd.PortAudioError) as exc:
                print(f"{label} capture failed: {exc}")
                failed = True
                continue
            if not folder.exists():
                folder.mkdir(parents=True)
            playback = corpus.wav_bytes(pcm)
            path = folder / f"{label.lower()}.wav"
            with path.open("xb") as output:
                output.write(playback)
            print(f"Original audio saved to {path}")
            print_measurements(pcm, timing)
            try:
                winsound.PlaySound(playback, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            except RuntimeError as exc:
                print(f"Playback failed: {exc}. Open the saved WAV locally.")
                failed = True
        return int(failed)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, InterruptedError):
        raise SystemExit(130) from None
