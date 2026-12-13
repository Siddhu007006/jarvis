"""Bounded binary framing for the private Checkpoint 1A worker channel."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from enum import IntEnum

VERSION = 1
CHARACTERIZATION_VERSION = 2
MAX_PAYLOAD = 262_144
MAX_TEXT = 131_072
MAX_ID = (1 << 64) - 1
LENGTH = struct.Struct("!I")
HEADER = struct.Struct("!BBQ16s")
MIN_BODY = HEADER.size + 2
MAX_BODY = HEADER.size + MAX_PAYLOAD
READ_SIZE = 8192


class Kind(IntEnum):
    HELLO = 1
    READY = 2
    REQUEST = 3
    RESULT = 4
    ERROR = 5
    PING = 6
    PONG = 7
    SHUTDOWN = 8
    ACK = 9


class ProtocolError(ValueError):
    """Peer frame cannot be accepted."""


class RequestError(ValueError):
    """A framed request cannot be executed."""


@dataclass(frozen=True)
class Frame:
    kind: Kind
    request_id: int
    instance: bytes
    payload: dict
    version: int = VERSION


def text_valid(value):
    return isinstance(value, str) and len(value) <= MAX_TEXT and value.isascii()


def validate(frame: Frame) -> None:
    """Validate the body schema. Bad operation arguments can return ERROR."""
    data = frame.payload
    if type(data) is not dict:
        raise ProtocolError("payload must be an object")
    if frame.kind in (Kind.HELLO, Kind.READY):
        if frame.request_id != 0:
            raise ProtocolError("handshake ID must be zero")
    elif frame.request_id == 0 and frame.kind != Kind.ERROR:
        raise ProtocolError("operation ID must be positive")
    if frame.version == CHARACTERIZATION_VERSION and frame.kind in (Kind.REQUEST, Kind.RESULT):
        _validate_characterization(frame)
        return
    if frame.kind == Kind.READY:
        if set(data) != {"pid"} or type(data["pid"]) is not int or not 0 < data["pid"] <= 0xffffffff:
            raise ProtocolError("invalid READY")
    elif frame.kind == Kind.REQUEST:
        if set(data) != {"op", "text"} or not isinstance(data["op"], str) or not text_valid(data["text"]):
            raise RequestError("INVALID_REQUEST")
        if data["op"] != "echo":
            raise RequestError("UNSUPPORTED_OPERATION")
    elif frame.kind == Kind.RESULT:
        if set(data) != {"text"} or not text_valid(data["text"]):
            raise ProtocolError("invalid RESULT")
    elif frame.kind == Kind.ERROR:
        if set(data) != {"code", "fatal"} or type(data["fatal"]) is not bool:
            raise ProtocolError("invalid ERROR")
        codes = ("UNSUPPORTED_VERSION", "PROTOCOL_ERROR") if data["fatal"] else (
            "UNSUPPORTED_OPERATION", "INVALID_REQUEST",
        )
        if frame.version == CHARACTERIZATION_VERSION and data["fatal"]:
            codes += ("ASSET_MISMATCH", "RUNTIME_UNSUPPORTED", "MODEL_LOAD_FAILED",
                      "DECODE_FAILED", "NATIVE_ALLOCATION_FAILED")
        if data["code"] not in codes or (frame.request_id == 0 and not data["fatal"]):
            raise ProtocolError("invalid ERROR code or ID")
    elif data:
        raise ProtocolError("unexpected payload fields")


def _short_string(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit


def _digest(value):
    return _short_string(value, 64) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _validate_characterization(frame):
    data = frame.payload
    op = data.get("op")
    if frame.kind == Kind.REQUEST:
        if op == "LOAD_MODEL" and set(data) == {"op", "snapshot", "requested"}:
            if _short_string(data["snapshot"], 2048) and _digest(data["requested"]):
                return
        if op == "TRANSCRIBE_FIXTURE" and set(data) == {"op", "fixture", "digest"}:
            if data["fixture"] == "mk37_phrase_v1" and _digest(data["digest"]):
                return
    elif op == "LOAD_MODEL" and set(data) == {"op", "observed", "effective", "elapsed_ns"}:
        if (_digest(data["observed"]) and isinstance(data["effective"], dict)
                and type(data["elapsed_ns"]) is int and data["elapsed_ns"] >= 0):
            return
    elif op == "TRANSCRIBE_FIXTURE" and set(data) == {"op", "text", "segments", "elapsed_ns"}:
        if (isinstance(data["text"], str) and len(data["text"]) <= 512
                and type(data["segments"]) is int and 0 <= data["segments"] <= 64
                and type(data["elapsed_ns"]) is int and data["elapsed_ns"] >= 0):
            return
    raise ProtocolError("invalid characterization message")


def encode(frame: Frame) -> bytes:
    validate(frame)
    try:
        header = HEADER.pack(frame.version, frame.kind, frame.request_id, frame.instance)
        payload = json.dumps(frame.payload, separators=(",", ":"), ensure_ascii=True,
                             allow_nan=False).encode("ascii")
    except (struct.error, TypeError, ValueError, RecursionError) as exc:
        raise ProtocolError("invalid outbound frame") from exc
    if len(frame.instance) != 16 or not MIN_BODY <= len(header) + len(payload) <= MAX_BODY:
        raise ProtocolError("outbound frame exceeds limits")
    return LENGTH.pack(len(header) + len(payload)) + header + payload


def _object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ProtocolError("duplicate JSON key")
    return result


def _nonfinite(_value):
    raise ProtocolError("non-finite JSON number")


class Decoder:
    """Incremental decoder. A prefix is checked before accepting body bytes."""

    def __init__(self, version=VERSION):
        self._prefix = bytearray()
        self._body = bytearray()
        self._length = None
        self._version = version

    def feed(self, data: bytes):
        view = memoryview(data)
        while view:
            if self._length is None:
                count = min(LENGTH.size - len(self._prefix), len(view))
                self._prefix.extend(view[:count])
                view = view[count:]
                if len(self._prefix) < LENGTH.size:
                    continue
                length, = LENGTH.unpack(self._prefix)
                self._prefix.clear()
                if not MIN_BODY <= length <= MAX_BODY:
                    raise ProtocolError("invalid frame length")
                self._length = length
            count = min(self._length - len(self._body), len(view))
            self._body.extend(view[:count])
            view = view[count:]
            if len(self._body) == self._length:
                body, self._body = self._body, bytearray()
                self._length = None
                version, tag, request_id, instance = HEADER.unpack_from(body)
                try:
                    kind = Kind(tag)
                    # A different protocol version need not use our payload encoding.
                    payload = {} if version != self._version else json.loads(
                        body[HEADER.size:].decode("utf-8"), object_pairs_hook=_object,
                        parse_constant=_nonfinite,
                    )
                except (UnicodeError, ValueError, RecursionError) as exc:
                    raise ProtocolError("malformed frame body") from exc
                yield Frame(kind, request_id, instance, payload, version)

    def eof(self):
        if self._prefix or self._length is not None:
            raise ProtocolError("truncated frame")
