"""Focused wire format and frame bound tests for Checkpoint 1A."""

import unittest

from core.isolated_worker import protocol as wire

TOKEN = bytes(range(16))


def raw_frame(kind, request_id, payload, version=wire.VERSION):
    body = wire.HEADER.pack(version, kind, request_id, TOKEN) + payload
    return wire.LENGTH.pack(len(body)) + body


class ProtocolTests(unittest.TestCase):
    def test_fragmentation_and_combined_frames(self):
        frames = [wire.Frame(wire.Kind.PING, 1, TOKEN, {}), wire.Frame(wire.Kind.PONG, 1, TOKEN, {})]
        data = b"".join(wire.encode(frame) for frame in frames)
        decoder = wire.Decoder()
        observed = []
        for start, end in ((0, 1), (1, 4), (4, 11), (11, len(data))):
            observed.extend(decoder.feed(data[start:end]))
        decoder.eof()
        self.assertEqual(observed, frames)

    def test_oversize_is_rejected_from_prefix_alone(self):
        decoder = wire.Decoder()
        with self.assertRaisesRegex(wire.ProtocolError, "length"):
            list(decoder.feed(wire.LENGTH.pack(wire.MAX_BODY + 1)))
        self.assertEqual(len(decoder._body), 0)

    def test_payload_limit_and_serialized_limit_are_independent(self):
        with self.assertRaises(wire.RequestError):
            wire.encode(wire.Frame(wire.Kind.REQUEST, 1, TOKEN, {"op": "echo", "text": "x" * (wire.MAX_TEXT + 1)}))
        text = chr(1) * wire.MAX_TEXT
        self.assertTrue(wire.text_valid(text))
        for kind, payload in (
            (wire.Kind.REQUEST, {"op": "echo", "text": text}),
            (wire.Kind.RESULT, {"text": text}),
        ):
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(wire.ProtocolError, "exceeds"):
                    wire.encode(wire.Frame(kind, 1, TOKEN, payload))

    def test_malformed_or_truncated_input(self):
        for payload in (b"{", b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":"\xff"}'):
            if len(payload) < 2:
                payload += b" "
            with self.subTest(payload=payload):
                with self.assertRaises(wire.ProtocolError):
                    list(wire.Decoder().feed(raw_frame(wire.Kind.PING, 1, payload)))
        valid = wire.encode(wire.Frame(wire.Kind.PING, 1, TOKEN, {}))
        for prefix in (valid[:2], valid[:7], valid[:-1]):
            decoder = wire.Decoder()
            self.assertEqual(list(decoder.feed(prefix)), [])
            with self.assertRaisesRegex(wire.ProtocolError, "truncated"):
                decoder.eof()

    def test_schema_errors_and_unsupported_version_are_distinct(self):
        error = wire.Frame(wire.Kind.ERROR, 1, TOKEN, {"code": "INVALID_REQUEST", "fatal": False})
        self.assertEqual(list(wire.Decoder().feed(wire.encode(error))), [error])
        mismatch, = wire.Decoder().feed(raw_frame(wire.Kind.HELLO, 0, b"unsupported", 2))
        self.assertEqual(mismatch.version, 2)
        with self.assertRaises(wire.RequestError):
            wire.validate(wire.Frame(wire.Kind.REQUEST, 1, TOKEN, {"op": "unknown", "text": ""}))
        with self.assertRaises(wire.ProtocolError):
            wire.validate(wire.Frame(wire.Kind.PING, 0, TOKEN, {}))
