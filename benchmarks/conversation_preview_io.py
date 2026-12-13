"""Terminal WAV input for the opt-in conversation preview."""

import io
from pathlib import Path
import wave

from core.speech_input import (
    MAX_PCM_BYTES, RATE, SpeechProvider, SpeechResult, SpeechTurn, SpeechUnavailable, local_speech, record_microphone,
)

def read_turn(read, prompt):
    turn = read(prompt)
    if isinstance(turn, SpeechTurn):
        return turn
    text = turn.strip()
    if text.casefold() == "/speech":
        raise ValueError("Supply a WAV path after /speech.")
    if not text.casefold().startswith("/speech "):
        return text
    path = Path(text.split(" ", 1)[1].strip().strip('"')).expanduser()
    if not path.is_file():
        raise ValueError("Choose an existing PCM16 WAV file.")
    with path.open("rb") as source:
        maximum = MAX_PCM_BYTES + 4096
        data = source.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("WAV exceeds the preview limit.")
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (1, 2, RATE, "NONE"):
                raise ValueError("Choose a mono 16 kHz PCM16 WAV.")
            frames = audio.getnframes()
            if not 0 < frames * 2 <= MAX_PCM_BYTES:
                raise ValueError("WAV duration is outside the preview limit.")
            pcm = audio.readframes(frames)
    except EOFError as exc:
        raise ValueError("WAV header is incomplete.") from exc
    if len(pcm) != frames * 2:
        raise ValueError("WAV samples are incomplete.")
    return SpeechTurn(pcm)
