import unittest

from nebulaone_server.protocol import (
    MAX_LINE_BYTES,
    NDJSONDecoder,
    PROTOCOL_VERSION,
    ProtocolError,
    decode_message,
    encode_message,
    validate_message,
)


def hello(**overrides):
    msg = {
        "type": "hello",
        "proto_ver": PROTOCOL_VERSION,
        "client_id": "client-1",
        "platform": "macos",
        "displays": [
            {
                "id": "main",
                "bounds_pt": [0, 0, 1440, 900],
                "scale": 2.0,
                "bounds_px": [0, 0, 2880, 1800],
            }
        ],
        "capabilities": {
            "screen": True,
            "mic": True,
            "speaker": True,
            "input": True,
            "overlay": True,
            "a11y": True,
        },
    }
    msg.update(overrides)
    return msg


def welcome(**overrides):
    msg = {
        "type": "welcome",
        "proto_ver": PROTOCOL_VERSION,
        "session_id": "abc123",
        "server_manifest": {
            "actor": {"model": "scripted-v0"},
            "roles": {"actor": "local"},
        },
    }
    msg.update(overrides)
    return msg


SAMPLES = [
    ("c2s", hello()),
    (
        "c2s",
        {
            "type": "frame",
            "ts": 1.5,
            "display_id": "main",
            "keyframe": True,
            "tiles": [[0, 0, 100, 50]],
            "image_b64": "aGVsbG8=",
        },
    ),
    ("c2s", {"type": "audio_ul", "ts": 2.0, "pcm_b64": "AAAA", "sample_rate": 16000}),
    ("c2s", {"type": "text", "ts": 3.0, "text": "Open Notes"}),
    ("c2s", {"type": "user_takeover", "ts": 4.0}),
    ("c2s", {"type": "confirm_response", "request_id": "r1", "allow": True}),
    ("c2s", {"type": "ping"}),
    ("c2s", {"type": "ping", "ts": 9.5}),
    ("c2s", {"type": "stop"}),
    ("c2s", {"type": "stop", "reason": "user pressed stop"}),
    ("s2c", welcome()),
    ("s2c", {"type": "action", "line": "click 76 124", "seq": 1, "ts": 1.0}),
    ("s2c", {"type": "overlay", "op": "clear"}),
    ("s2c", {"type": "overlay", "op": "text", "payload": {"text": "hi", "x": 10, "y": 20}}),
    ("s2c", {"type": "audio_dl", "ts": 5.0, "pcm_b64": "BBBB", "sample_rate": 24000}),
    (
        "s2c",
        {
            "type": "confirm_request",
            "request_id": "r1",
            "verb": "delete",
            "description": "Delete 3 files",
        },
    ),
    ("s2c", {"type": "status", "state": "idle", "model": "scripted-v0", "usage": {"steps": 2}}),
    ("s2c", {"type": "stop", "reason": "user"}),
    ("s2c", {"type": "pong", "ts": 9.5}),
    ("s2c", {"type": "error", "code": "bad_message", "message": "nope"}),
]


class RoundTripTests(unittest.TestCase):
    def test_all_sample_messages_roundtrip(self):
        for direction, msg in SAMPLES:
            with self.subTest(msg=msg["type"], direction=direction):
                raw = encode_message(msg, direction)
                self.assertTrue(raw.endswith(b"\n"))
                self.assertEqual(decode_message(raw, direction), msg)

    def test_encode_preserves_unicode_and_newline_escaping(self):
        msg = {"type": "text", "ts": 1.0, "text": "héllo 世界\nline two"}
        raw = encode_message(msg, "c2s")
        self.assertEqual(raw.count(b"\n"), 1)
        self.assertEqual(decode_message(raw, "c2s"), msg)

    def test_decode_accepts_str_without_newline(self):
        msg = {"type": "ping"}
        self.assertEqual(decode_message('{"type":"ping"}', "c2s"), msg)

    def test_validate_returns_type(self):
        self.assertEqual(validate_message(hello(), "c2s"), "hello")
        self.assertEqual(validate_message(welcome(), "s2c"), "welcome")

    def test_wrong_direction(self):
        with self.assertRaises(ProtocolError):
            validate_message({"type": "action", "line": "click 1 1", "seq": 1}, "c2s")
        with self.assertRaises(ProtocolError):
            validate_message(hello(), "s2c")

    def test_invalid_direction_value_error(self):
        with self.assertRaises(ValueError):
            validate_message(hello(), "sideways")


class ValidationFailureTests(unittest.TestCase):
    def test_messages_are_rejected(self):
        cases = [
            (None, {"client_id": "x"}, "type"),
            (None, {"type": ""}, "type"),
            (None, {"type": "nope"}, "unknown message type"),
            ("c2s", {"type": "action", "line": "click 1 1", "seq": 1}, "not allowed in direction"),
            ("c2s", hello(displays=[]), "at least one display"),
            ("c2s", hello(capabilities={"screen": "yes"}), "booleans"),
            ("c2s", hello(proto_ver=0), "proto_ver"),
            (
                "c2s",
                hello(
                    displays=[
                        {"id": "main", "bounds_pt": [0, 0, 1, 1], "scale": 0, "bounds_px": [0, 0, 1, 1]}
                    ]
                ),
                "scale",
            ),
            (
                "c2s",
                hello(
                    displays=[
                        {"id": "", "bounds_pt": [0, 0, 1, 1], "scale": 1, "bounds_px": [0, 0, 1, 1]}
                    ]
                ),
                "display.id",
            ),
            (
                "c2s",
                hello(
                    displays=[
                        {"id": "main", "bounds_pt": [0, 0, 1], "scale": 1, "bounds_px": [0, 0, 1, 1]}
                    ]
                ),
                "bounds_pt",
            ),
            ("s2c", {"type": "action", "line": "   ", "seq": 1}, "line"),
            ("s2c", {"type": "action", "line": "click 1 1", "seq": 0}, "seq"),
            ("s2c", {"type": "status", "state": "bogus"}, "state"),
            ("s2c", {"type": "overlay", "op": "blink"}, "op"),
            ("c2s", {"type": "audio_ul", "ts": 1, "pcm_b64": "", "sample_rate": 0}, "sample_rate"),
            ("s2c", {"type": "error", "code": "", "message": "x"}, "code"),
            ("c2s", {"type": "frame", "ts": 1, "display_id": "main", "tiles": [[0, 0, 1]]}, "tile"),
            ("c2s", {"type": "text", "ts": "now", "text": "x"}, "must be of type num"),
            ("c2s", {"type": "text", "ts": 1}, "missing required field 'text'"),
            ("s2c", {"type": "pong", "ts": "soon"}, "must be of type num"),
            (
                "c2s",
                {"type": "frame", "ts": float("nan"), "display_id": "main"},
                "must be of type num",
            ),
            ("c2s", {"type": "confirm_response", "request_id": "r1", "allow": "yes"}, "must be of type bool"),
        ]
        for direction, msg, needle in cases:
            with self.subTest(msg=msg, needle=needle):
                with self.assertRaises(ProtocolError) as ctx:
                    if direction is None:
                        validate_message(msg)
                    else:
                        validate_message(msg, direction)
                self.assertIn(needle, str(ctx.exception))


class CodecTests(unittest.TestCase):
    def test_invalid_json_raises(self):
        with self.assertRaises(ProtocolError) as ctx:
            decode_message(b"{not json\n")
        self.assertIn("invalid JSON", str(ctx.exception))

    def test_non_utf8_raises(self):
        with self.assertRaises(ProtocolError) as ctx:
            decode_message(b"\xff\xfe\n")
        self.assertIn("UTF-8", str(ctx.exception))

    def test_empty_raises(self):
        with self.assertRaises(ProtocolError) as ctx:
            decode_message(b"   ")
        self.assertIn("empty message", str(ctx.exception))

    def test_non_object_rejected(self):
        with self.assertRaises(ProtocolError) as ctx:
            decode_message(b"[1,2]")
        self.assertIn("JSON object", str(ctx.exception))

    def test_oversize_message_rejected(self):
        big = "x" * (MAX_LINE_BYTES + 1)
        with self.assertRaises(ProtocolError) as ctx:
            decode_message(big)
        self.assertIn("exceeds", str(ctx.exception))

    def test_encode_rejects_nan(self):
        with self.assertRaises(ProtocolError):
            encode_message({"type": "frame", "ts": float("nan"), "display_id": "main"})

    def test_encode_validates_direction(self):
        with self.assertRaises(ProtocolError):
            encode_message({"type": "action", "line": "click 1 1", "seq": 1}, "c2s")


class NDJSONDecoderTests(unittest.TestCase):
    def setUp(self):
        self.hello = encode_message(hello(), "c2s")
        self.text = encode_message({"type": "text", "ts": 1.0, "text": "hi"}, "c2s")

    def test_partial_then_complete(self):
        dec = NDJSONDecoder(direction="c2s")
        self.assertEqual(dec.feed(self.hello[:10]), [])
        self.assertEqual(dec.pending_bytes, 10)
        rest = self.hello[10:] + self.text[:5]
        self.assertEqual([m["type"] for m in dec.feed(rest)], ["hello"])
        self.assertEqual([m["type"] for m in dec.feed(self.text[5:])], ["text"])
        self.assertEqual(dec.pending_bytes, 0)

    def test_multiple_messages_single_feed(self):
        dec = NDJSONDecoder(direction="c2s")
        msgs = dec.feed(self.hello + self.text)
        self.assertEqual([m["type"] for m in msgs], ["hello", "text"])

    def test_split_at_every_byte_boundary_handles_multibyte_utf8(self):
        raw = encode_message({"type": "text", "ts": 1.0, "text": "héllo 世界"}, "c2s")
        for cut in range(1, len(raw)):
            with self.subTest(cut=cut):
                dec = NDJSONDecoder(direction="c2s")
                msgs = dec.feed(raw[:cut]) + dec.feed(raw[cut:])
                self.assertEqual(len(msgs), 1)
                self.assertEqual(msgs[0]["text"], "héllo 世界")

    def test_blank_lines_skipped(self):
        dec = NDJSONDecoder(direction="c2s")
        msgs = dec.feed(b"\n\n" + self.hello + b"\r\n")
        self.assertEqual([m["type"] for m in msgs], ["hello"])

    def test_oversize_without_newline_raises(self):
        dec = NDJSONDecoder(max_line_bytes=32, direction="c2s")
        with self.assertRaises(ProtocolError) as ctx:
            dec.feed(b"x" * 33)
        self.assertIn("exceeds 32", str(ctx.exception))

    def test_oversize_line_with_newline_raises(self):
        dec = NDJSONDecoder(max_line_bytes=32, direction="c2s")
        with self.assertRaises(ProtocolError):
            dec.feed(b"x" * 33 + b"\n")

    def test_invalid_json_line_raises(self):
        dec = NDJSONDecoder(direction="c2s")
        with self.assertRaises(ProtocolError):
            dec.feed(b"{oops}\n")

    def test_direction_enforced(self):
        dec = NDJSONDecoder(direction="c2s")
        with self.assertRaises(ProtocolError):
            dec.feed(encode_message({"type": "action", "line": "click 1 1", "seq": 1}, "s2c"))

    def test_feed_requires_bytes(self):
        dec = NDJSONDecoder(direction="c2s")
        with self.assertRaises(TypeError):
            dec.feed("hello")


if __name__ == "__main__":
    unittest.main()
