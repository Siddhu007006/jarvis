"""Fixed beam-5 entry point for the diagnostic's contained benchmark worker."""

from pathlib import Path
import sys


def beam5_decode(decode):
    if decode.get("beam_size") != 1:
        raise ValueError("Expected the approved beam-1 decoding configuration.")
    return {**decode, "beam_size": 5}


if __name__ == "__main__":
    if len(sys.argv) != 6 or sys.argv[1:3] != ["--benchmark", "--pipe-handles"]:
        raise SystemExit("Beam-5 worker requires the contained benchmark launch.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "isolated_worker"))
    import whisper_characterization as whisper
    import worker

    whisper.DECODE_ARGS = beam5_decode(whisper.DECODE_ARGS)
    raise SystemExit(worker.main())
