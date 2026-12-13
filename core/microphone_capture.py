"""Shared bounded microphone capture; independent of benchmark and provider code."""

import threading
import time


RATE = 16_000
PCM_LIMIT = 12 * RATE * 2
BLOCK_FRAMES = 1024
LEAD_FRAMES = RATE * 5 // 4


def capture_with_ready(device, audio, sentence, *, tell=print, cancel=None, require_enter=False,
                       finish_event=None, automatic=False, speech_detector=None, silence_timeout=5.5):
    """Collect bounded, unmodified PCM with a cue after valid input frames arrive."""
    if automatic and speech_detector is None:
        raise ValueError("Automatic capture needs a speech detector.")

    first_block = threading.Event()
    pre_speech = threading.Event()
    finished = threading.Event()
    pcm = bytearray()
    speak_after_frames = None
    problem = None
    timing = {}

    def on_audio(data, frames, _clock, status):
        nonlocal problem
        if status or len(data) != frames * 2:
            problem = str(status) if status else "malformed PCM block"
            first_block.set()
            pre_speech.set()
            raise audio.CallbackAbort
        pcm.extend(bytes(data)[:PCM_LIMIT - len(pcm)])
        if not first_block.is_set():
            timing["first_pcm"] = time.monotonic()
            first_block.set()
        if speak_after_frames is not None and len(pcm) // 2 >= speak_after_frames:
            pre_speech.set()
        if len(pcm) >= PCM_LIMIT:
            raise audio.CallbackStop

    def check_input():
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Recording cancelled.")
        if problem:
            raise ValueError(f"Capture callback reported {problem}.")

    def key_pressed():
        if automatic:
            return ""
        if finish_event is not None:
            return "\r" if finish_event.is_set() else ""
        import msvcrt

        key = msvcrt.getwch() if msvcrt.kbhit() else ""
        if key in ("\x1b", "\x03"):
            raise InterruptedError("Recording cancelled.")
        return key

    def wait_for(signal, message):
        deadline = time.monotonic() + 4
        while not signal.wait(.03):
            check_input()
            key_pressed()
            if time.monotonic() >= deadline:
                raise ValueError(message)
        check_input()

    check_input()
    timing["open_requested"] = time.monotonic()
    stopped_by_enter = False
    with audio.RawInputStream(device=device, samplerate=RATE, channels=1, dtype="int16",
                              blocksize=BLOCK_FRAMES, callback=on_audio, finished_callback=finished.set):
        timing["stream_started"] = time.monotonic()
        wait_for(first_block, "No valid microphone audio before READY.")
        tell("READY. Stay quiet until SPEAK.")
        timing["ready"] = time.monotonic()
        speak_after_frames = len(pcm) // 2 + LEAD_FRAMES
        wait_for(pre_speech, "Could not buffer the pre-speech interval.")
        timing["speak"] = time.monotonic()
        timing["frames_at_speak"] = len(pcm) // 2
        cue = f"SPEAK: {sentence}" if sentence else "SPEAK now."
        if automatic:
            tell(f"{cue} Pause when finished.")
        else:
            tell(f"{cue} Click Finish recording after a short pause." if finish_event is not None
                 else f"{cue} Press Enter after a short pause. Esc discards the turn.")
        cutoff = timing["stream_started"] + 12
        next_check = time.monotonic()
        while not finished.wait(.03) and time.monotonic() < cutoff:
            check_input()
            now = time.monotonic()
            if automatic and now >= next_check:
                next_check = now + .25
                snapshot = bytes(pcm)
                cue_frame = timing["frames_at_speak"]
                bounds = speech_detector(snapshot, cue_frame)
                if bounds:
                    if len(snapshot) // 2 - bounds[1] >= int(RATE * .75):
                        break
                elif now - timing["speak"] >= silence_timeout:
                    break
            if key_pressed() == "\r":
                stopped_by_enter = True
                break
    timing["closed"] = time.monotonic()
    check_input()
    if require_enter and not automatic and not stopped_by_enter:
        if finish_event is not None:
            raise ValueError("Recording reached its limit. Start another turn and finish before 12 seconds.")
        raise ValueError("Recording ended before Enter. Start another turn and press Enter to finish.")
    if not 0 < len(pcm) <= PCM_LIMIT:
        raise ValueError("Captured audio is outside the allowed duration (more than 0 s, up to 12 s).")
    return bytes(pcm), timing
