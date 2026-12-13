"""One local WinRT synthesis request in a disposable Windows process."""

from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
from sysconfig import get_path
from tempfile import TemporaryFile
from time import monotonic
import wave


MAX_REQUEST_BYTES = 64 * 1024
MAX_WAVE_BYTES = 120 * 48_000 * 4 + 4096
SYNTHESIS_TIMEOUT_S = 20.


class NativeSpeechUnavailable(RuntimeError):
    """The optional Windows projection could not produce a playable WAV."""


def available():
    if sys.platform != "win32":
        return False
    spec = find_spec("winrt")
    locations = spec.submodule_search_locations if spec else None
    return any((Path(path) / "windows" / "media" / "speechsynthesis" / "__init__.py").is_file()
               for path in (locations or ()))


def worker_command(*, projection_path=None):
    # Start the actual interpreter. Killing a Windows venv redirector can leave
    # its interpreter alive. The base interpreter has the project's ABI and the
    # explicit site-packages path supplies the optional pinned projection.
    paths = [get_path("purelib")]
    if projection_path:
        paths.insert(0, str(projection_path))
    bootstrap = "import runpy,sys; sys.path[:0]=sys.argv[1:-1]; runpy.run_path(sys.argv[-1],run_name='__main__')"
    return [sys._base_executable, "-I", "-B", "-c", bootstrap, *paths, str(Path(__file__).resolve())]


def synthesize(text, target, *, female_only=False, cancel=None):
    """Write WAV output and reap the worker before returning or falling back."""
    request = json.dumps({"text": text, "female_only": female_only}, ensure_ascii=False).encode("utf-8")
    if len(request) > MAX_REQUEST_BYTES:
        raise NativeSpeechUnavailable("Windows speech request is too large.")
    if cancel is not None and cancel.is_set():
        raise InterruptedError

    created = succeeded = False
    try:
        with TemporaryFile() as source, target.open("xb") as output:
            created = True
            source.write(request)
            source.seek(0)
            process = subprocess.Popen(worker_command(), stdin=source, stdout=output, stderr=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
            try:
                deadline = monotonic() + SYNTHESIS_TIMEOUT_S
                while process.poll() is None:
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired("WinRT", SYNTHESIS_TIMEOUT_S)
                    try:
                        process.wait(timeout=min(.05, remaining))
                    except subprocess.TimeoutExpired:
                        continue
                if process.returncode:
                    raise NativeSpeechUnavailable(f"Native Windows synthesis exited with code {process.returncode}.")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3.)
        if cancel is not None and cancel.is_set():
            raise InterruptedError
        with wave.open(str(target), "rb") as audio:
            if not (audio.getsampwidth() == 2 and audio.getnchannels() in (1, 2)
                    and 8_000 <= audio.getframerate() <= 48_000
                    and 0 < audio.getnframes() <= 120 * audio.getframerate()):
                raise NativeSpeechUnavailable("Native Windows synthesis returned unsupported audio.")
            audio.setpos(audio.getnframes() - 1)
            if len(audio.readframes(1)) != 2 * audio.getnchannels():
                raise NativeSpeechUnavailable("Native Windows synthesis returned incomplete audio.")
        succeeded = True
    except (EOFError, wave.Error) as error:
        raise NativeSpeechUnavailable("Native Windows synthesis returned invalid WAV output.") from error
    finally:
        if created and not succeeded:
            target.unlink(missing_ok=True)


def _write_voice(text, female_only, output):
    from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer, VoiceGender
    from winrt.windows.storage.streams import InputStreamOptions

    init_apartment(ApartmentType.MULTI_THREADED)
    try:
        with SpeechSynthesizer() as synth:
            if female_only:
                voices = [v for v in SpeechSynthesizer.all_voices
                          if v.gender == VoiceGender.FEMALE and v.language.casefold().startswith("en-")]
                voice = next((v for v in voices if v.display_name.casefold().startswith("microsoft zira")), None)
                voice = voice or next((v for v in voices if v.language.casefold() == "en-gb"), None)
                voice = voice or next(iter(voices), None)
                if voice is None:
                    return 42
                synth.voice = voice
            with synth.synthesize_text_to_stream_async(text).get() as stream:
                remaining = stream.size
                if not 0 < remaining <= MAX_WAVE_BYTES:
                    return 3
                buffer = bytearray(64 * 1024)
                while remaining:
                    data = stream.read_async(buffer, min(remaining, len(buffer)), InputStreamOptions.NONE).get()
                    if not 0 < len(data) <= remaining:
                        return 4
                    remaining -= output.write(memoryview(data))
        return 0
    finally:
        uninit_apartment()


def main():
    import msvcrt
    import os

    payload = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    if len(payload) > MAX_REQUEST_BYTES:
        return 2
    request = json.loads(payload)
    if type(request.get("text")) is not str or type(request.get("female_only")) is not bool:
        return 2
    msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    return _write_voice(request["text"], request["female_only"], sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())
