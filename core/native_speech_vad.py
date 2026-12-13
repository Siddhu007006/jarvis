"""Optional local native speech-boundary detector; no model or audio storage."""
import ctypes
from functools import lru_cache
from pathlib import Path
import sys


class NativeVADUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _function():
    if sys.platform != "win32":
        return None
    try:
        library = ctypes.CDLL(str(Path(__file__).resolve().parent / "native" / "speech_vad.dll"))
        fn = library.mk37_speech_bounds
        fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int,
                       ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        fn.restype = ctypes.c_int
        return fn
    except (OSError, AttributeError):
        return None


def speech_bounds(pcm, cue_frame):
    fn = _function()
    if fn is None or type(pcm) is not bytes or type(cue_frame) is not int or not 0 <= cue_frame <= 0x7fffffff:
        raise NativeVADUnavailable
    start, end = ctypes.c_int(), ctypes.c_int()
    status = fn(pcm, len(pcm), cue_frame, ctypes.byref(start), ctypes.byref(end))
    if status not in (0, 1):
        raise NativeVADUnavailable
    return (start.value, end.value) if status == 1 else None
