"""Synthetic worker executable. Standard output carries protocol bytes only."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time

# -I keeps normal import paths isolated. This script only needs its own
# sibling modules, resolved from the same explicit path the launcher used.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import containment as native
import protocol as wire

_HOLD_S = 60


def stdio(handles):
    api = native.Native()
    standard = [msvcrt.get_osfhandle(fd) for fd in range(3)]
    for fd, handle in enumerate(standard):
        msvcrt.setmode(fd, os.O_BINARY)
        os.set_handle_inheritable(handle, False)
    for given in handles:
        if given in standard:
            continue
        # The redirector can forward both a duplicate standard handle and
        # the original inheritable handle. Verify object identity before
        # closing an inherited alias. Raw handle numbers can be recycled.
        if any(api.probe_handle("CompareObjectHandles", given, handle)["result"] for handle in standard):
            api.checked("CloseHandle", given)


def write(fd, data):
    while data:
        count = os.write(fd, data)
        if not count:
            raise BrokenPipeError("worker pipe made no progress")
        data = data[count:]


def send(kind, request, payload, *, version=wire.VERSION):
    write(1, wire.encode(wire.Frame(kind, request.request_id, request.instance, payload, version)))


def hold():
    time.sleep(_HOLD_S)


def spawn_descendant(directory, role):
    with (directory / f"{role}-stderr.txt").open("wb") as errors:
        return subprocess.Popen(
            [sys._base_executable, "-I", "-B", str(Path(__file__).resolve()),
             "--descendant", role, "--scratch", str(directory)],
            close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
        )


def descendant(args):
    directory = Path(args.scratch)
    if args.descendant == "child":
        spawn_descendant(directory, "grandchild")
    # Check that no inherited protocol pipe is addressable at the candidate
    # handle numbers. The descendant's standard streams are DEVNULL.
    candidates = json.loads((directory / "endpoints.json").read_text(encoding="utf-8"))
    api = native.Native()
    probes = [{"handle": value, **api.probe_handle("GetFileType", value)} for value in candidates]
    inherited = [item["handle"] for item in probes if item["result"] == 3]
    record = {"pid": os.getpid(), "inherited_pipe_candidates": inherited, "probes": probes}
    partial = directory / f"{args.descendant}.partial"
    partial.write_text(json.dumps(record), encoding="utf-8")
    partial.replace(directory / f"{args.descendant}.json")
    hold()


def _on_hello(args, request):
    if request.version != wire.VERSION:
        send(wire.Kind.ERROR, request, {"code": "UNSUPPORTED_VERSION", "fatal": True})
        return False
    wire.validate(request)
    if args.fixture == "startup-hang":
        write(2, b"startup-stalled\n")
        hold()
        return False
    if args.fixture == "version-mismatch":
        send(wire.Kind.READY, request, {"pid": os.getpid()}, version=wire.VERSION + 1)
        hold()
        return False
    if args.fixture == "tree":
        directory = Path(args.scratch)
        endpoints = [*args.pipe_handles, *(msvcrt.get_osfhandle(fd) for fd in range(3))]
        (directory / "endpoints.json").write_text(json.dumps(endpoints), encoding="utf-8")
        spawn_descendant(directory, "child")
    if args.probe_breakaway:
        subprocess.Popen(
            [sys._base_executable, "-I", "-B", args.probe_breakaway, "--breakaway", args.scratch],
            close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    if args.sentinel is not None:
        # The parent's unrelated manual-reset event must remain unsignaled.
        probe = native.Native().probe_handle("SetEvent", args.sentinel)
        write(2, f"sentinel-call={probe['result']} {json.dumps(probe)}\n".encode("ascii"))
    send(wire.Kind.READY, request, {"pid": os.getpid()})
    if args.fixture == "no-read":
        write(2, b"reader-paused\n")
        hold()
        return False
    return True


def _response(args, request):
    if request.kind is wire.Kind.PING:
        send(wire.Kind.PONG, request, {})
        return True
    if request.kind is wire.Kind.SHUTDOWN:
        send(wire.Kind.ACK, request, {})
        if args.fixture == "ack-hang":
            write(2, b"ack-sent\n")
            hold()
        return False
    if request.kind is not wire.Kind.REQUEST:
        raise wire.ProtocolError("unexpected request type")
    if args.fixture == "crash":
        os._exit(71)
    if args.fixture == "eof":
        os._exit(0)
    if args.fixture == "partial":
        value = wire.encode(wire.Frame(wire.Kind.RESULT, request.request_id,
                                       request.instance, {"text": request.payload["text"]}))
        write(1, value[:12])
        write(2, b"partial-response\n")
        hold()
        return False
    if args.fixture == "flood":
        write(2, b"d" * 262_144)
    if args.fixture == "late":
        write(2, b"request-received\n")
        time.sleep(1)
    if args.fixture == "bad-id":
        request = wire.Frame(request.kind, request.request_id + 1, request.instance, request.payload)
    send(wire.Kind.RESULT, request, {"text": request.payload["text"]})
    if args.fixture == "late":
        write(2, b"late-sent\n")
    return True


def run(args):
    decoder, instance, last_id = wire.Decoder(), None, 0
    while data := os.read(0, wire.READ_SIZE):
        for request in decoder.feed(data):
            if instance is None:
                if request.kind is not wire.Kind.HELLO or request.request_id != 0:
                    raise wire.ProtocolError("expected HELLO")
                if not _on_hello(args, request):
                    return
                instance = request.instance
                continue
            if (request.version != wire.VERSION or request.instance != instance
                    or request.request_id <= last_id):
                raise wire.ProtocolError("version, instance or ID mismatch")
            last_id = request.request_id
            try:
                wire.validate(request)
            except wire.RequestError as exc:
                send(wire.Kind.ERROR, request, {"code": str(exc), "fatal": False})
                continue
            except wire.ProtocolError:
                send(wire.Kind.ERROR, request, {"code": "PROTOCOL_ERROR", "fatal": True})
                raise
            if not _response(args, request):
                return
    decoder.eof()


class AudioTransfer:
    """One digest-bound input. Drop partial bytes whenever a transfer fails."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.clip_id = self.digest = None
        self.size = self.index = 0
        self.buffer = bytearray()

    def receive(self, data):
        try:
            return self._receive(data)
        except Exception:
            self.clear()
            raise

    def _receive(self, data):
        operation, clip_id = data["op"], data["clip_id"]
        result = {"op": operation, "clip_id": clip_id}
        if operation == "BEGIN_AUDIO":
            if self.clip_id is not None:
                raise wire.ProtocolError("audio transfer already active")
            self.clip_id, self.digest, self.size = clip_id, data["sha256"], data["bytes"]
            return result, None
        if self.clip_id != clip_id:
            raise wire.ProtocolError("audio clip identity mismatch")
        if operation == "AUDIO_CHUNK":
            try:
                chunk = base64.b64decode(data["pcm"], validate=True)
            except ValueError:
                raise wire.ProtocolError("invalid audio encoding") from None
            expected = min(wire.PCM_CHUNK, self.size - len(self.buffer))
            if (data["index"] != self.index or not expected or len(chunk) != expected
                    or base64.b64encode(chunk).decode("ascii") != data["pcm"]):
                raise wire.ProtocolError("invalid audio chunk length or sequence")
            self.buffer.extend(chunk)
            self.index += 1
            return {**result, "index": data["index"]}, None
        if (operation != "TRANSCRIBE_AUDIO" or len(self.buffer) != self.size or data["sha256"] != self.digest
                or hashlib.sha256(self.buffer).hexdigest() != self.digest):
            raise wire.ProtocolError("incomplete or invalid audio digest")
        pcm = self.buffer
        result["sha256"] = self.digest
        self.clear()
        return result, pcm


def run_characterization(*, benchmark=False):
    # This module imports only standard-library helpers. Set offline flags
    # before the model operation can import faster-whisper or its libraries.
    import whisper_characterization as experiment

    experiment.offline()
    version = wire.BENCHMARK_VERSION if benchmark else wire.CHARACTERIZATION_VERSION
    decoder = wire.Decoder(version)
    model = experiment.WhisperExperiment(benchmark=benchmark)
    audio = AudioTransfer() if benchmark else None
    instance, last_id = None, 0
    while data := os.read(0, wire.READ_SIZE):
        for request in decoder.feed(data):
            if instance is None:
                if request.kind is not wire.Kind.HELLO or request.request_id != 0:
                    raise wire.ProtocolError("expected characterization HELLO")
                if request.version != version:
                    send(wire.Kind.ERROR, request, {"code": "UNSUPPORTED_VERSION", "fatal": True},
                         version=version)
                    return
                wire.validate(request)
                instance = request.instance
                send(wire.Kind.READY, request, {"pid": os.getpid()}, version=version)
                continue
            if (request.version != version or request.instance != instance or request.request_id <= last_id
                    or (benchmark and request.request_id != last_id + 1)):
                raise wire.ProtocolError("invalid characterization sequence")
            last_id = request.request_id
            wire.validate(request)
            if request.kind is wire.Kind.PING:
                send(wire.Kind.PONG, request, {}, version=version)
            elif request.kind is wire.Kind.SHUTDOWN:
                if audio is not None:
                    audio.clear()
                send(wire.Kind.ACK, request, {}, version=version)
                return
            elif request.kind is wire.Kind.REQUEST:
                try:
                    if request.payload["op"] == "LOAD_MODEL":
                        result = model.load(request.payload["snapshot"], request.payload["requested"])
                    elif benchmark:
                        if model.model is None:
                            raise experiment.CharacterizationError("PROTOCOL_ERROR")
                        checking = time.monotonic_ns()
                        result, pcm = audio.receive(request.payload)
                        if pcm is not None:
                            validation_ns = time.monotonic_ns() - checking
                            try:
                                result.update(model.transcribe_audio(pcm))
                                result["input_validation_ns"] = validation_ns
                                result["elapsed_ns"] += validation_ns
                            finally:
                                del pcm
                    else:
                        result = model.transcribe(request.payload["digest"])
                except experiment.CharacterizationError as exc:
                    code = str(exc)
                    cause = exc.__cause__
                    diagnostic = {"code": code, "exception_type": type(cause).__name__,
                                  "win32": getattr(cause, "winerror", None)}
                    write(2, (json.dumps(diagnostic) + "\n").encode("ascii"))
                    send(wire.Kind.ERROR, request, {"code": code, "fatal": True}, version=version)
                    return
                except wire.ProtocolError:
                    if not benchmark:
                        raise
                    send(wire.Kind.ERROR, request, {"code": "INVALID_AUDIO", "fatal": True}, version=version)
                    return
                send(wire.Kind.RESULT, request, result, version=version)
            else:
                raise wire.ProtocolError("unexpected characterization message type")
    decoder.eof()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pipe-handles", nargs=3, type=int)
    parser.add_argument("--fixture", choices=("tree", "startup-hang", "version-mismatch",
                         "no-read", "crash", "eof", "partial", "flood", "late", "bad-id", "ack-hang"))
    parser.add_argument("--scratch")
    parser.add_argument("--descendant", choices=("child", "grandchild"))
    parser.add_argument("--sentinel", type=int)
    parser.add_argument("--probe-breakaway")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--characterization", action="store_true")
    modes.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    if args.descendant:
        descendant(args)
        return 0
    stdio(args.pipe_handles)
    try:
        if args.characterization or args.benchmark:
            if args.fixture or args.sentinel or args.probe_breakaway or args.scratch:
                raise wire.ProtocolError("test fixtures unavailable in characterization mode")
            run_characterization(benchmark=args.benchmark)
        else:
            run(args)
    except (wire.ProtocolError, OSError):
        write(2, b"worker-channel-error\n")
        return 72
    finally:
        if args.fixture == "tree":
            # The causal fixtures remain alive independently of protocol EOF.
            hold()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
