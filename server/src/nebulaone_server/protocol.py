"""NebulaOne wire protocol v0: message schema, validation, and NDJSON codec.

M0 keeps the protocol dependency-free (stdlib only). Every message is a JSON
object with a string "type" field. On the wire, messages are newline-delimited
JSON (NDJSON), UTF-8 encoded, one object per line.

Directions:
  c2s - client -> server (hello, frame, audio_ul, text, user_takeover, confirm_response, ping, stop)
  s2c - server -> client (welcome, action, overlay, audio_dl, confirm_request, status, stop, pong, error)

"stop" is valid in both directions: the client asks to stop a task, and the
server can tell the client to stop.
"""

from __future__ import annotations

import json
import math
from typing import Any

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 8 * 1024 * 1024

CLIENT_TO_SERVER = frozenset(
    {"hello", "frame", "audio_ul", "text", "user_takeover", "confirm_response", "ping", "stop"}
)
SERVER_TO_CLIENT = frozenset(
    {"welcome", "action", "overlay", "audio_dl", "confirm_request", "status", "stop", "pong", "error"}
)
ALL_MESSAGE_TYPES = CLIENT_TO_SERVER | SERVER_TO_CLIENT

STATUS_STATES = frozenset({"idle", "listening", "acting", "paused", "stopped"})
OVERLAY_OPS = frozenset({"text", "draw", "clear"})


class ProtocolError(ValueError):
    """A wire message is malformed or violates the v0 schema."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_list(value: Any) -> bool:
    return isinstance(value, list)


def _is_dict(value: Any) -> bool:
    return isinstance(value, dict)


_TYPE_CHECKS = {
    "int": _is_int,
    "num": _is_number,
    "str": _is_str,
    "bool": _is_bool,
    "list": _is_list,
    "dict": _is_dict,
}

# Field name ending with "?" is optional; value is the expected type name.
_SPECS: dict[str, dict[str, str]] = {
    "hello": {
        "proto_ver": "int",
        "client_id": "str",
        "platform": "str",
        "displays": "list",
        "capabilities": "dict",
    },
    "frame": {
        "ts": "num",
        "display_id": "str",
        "keyframe?": "bool",
        "tiles?": "list",
        "image_b64?": "str",
        "observation?": "dict",
    },
    "audio_ul": {"ts": "num", "pcm_b64": "str", "sample_rate": "int"},
    "text": {"ts": "num", "text": "str"},
    "user_takeover": {"ts": "num"},
    "confirm_response": {"request_id": "str", "allow": "bool"},
    "ping": {"ts?": "num"},
    "welcome": {"proto_ver": "int", "session_id": "str", "server_manifest": "dict"},
    "action": {"line": "str", "seq": "int", "ts?": "num"},
    "overlay": {"op": "str", "payload?": "dict"},
    "audio_dl": {"ts": "num", "pcm_b64": "str", "sample_rate": "int"},
    "confirm_request": {"request_id": "str", "verb": "str", "description": "str"},
    "status": {"state": "str", "model?": "str", "usage?": "dict"},
    "stop": {"reason?": "str"},
    "pong": {"ts?": "num"},
    "error": {"code": "str", "message": "str"},
}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProtocolError(message)


def _validate_rect(value: Any, where: str) -> None:
    _require(
        isinstance(value, list) and len(value) == 4 and all(_is_number(v) for v in value),
        f"{where} must be a list of 4 numbers",
    )


def _validate_display(display: Any, where: str) -> None:
    _require(isinstance(display, dict), f"{where}: display must be an object")
    display_id = display.get("id")
    _require(
        isinstance(display_id, str) and display_id.strip() != "",
        f"{where}: display.id must be a non-empty string",
    )
    for key in ("bounds_pt", "bounds_px"):
        _validate_rect(display.get(key), f"{where}: display.{key}")
    scale = display.get("scale")
    _require(
        _is_number(scale) and float(scale) > 0,
        f"{where}: display.scale must be a positive number",
    )


def _semantic(mtype: str, msg: dict) -> None:
    if mtype == "hello":
        _require(msg["proto_ver"] >= 1, "hello: proto_ver must be >= 1")
        _require(msg["client_id"].strip() != "", "hello: client_id must be non-empty")
        _require(msg["platform"].strip() != "", "hello: platform must be non-empty")
        displays = msg["displays"]
        _require(len(displays) >= 1, "hello: displays must contain at least one display")
        for display in displays:
            _validate_display(display, "hello")
        for key, value in msg["capabilities"].items():
            _require(
                isinstance(key, str) and isinstance(value, bool),
                "hello: capabilities must map strings to booleans",
            )
    elif mtype == "welcome":
        _require(msg["proto_ver"] >= 1, "welcome: proto_ver must be >= 1")
        _require(msg["session_id"].strip() != "", "welcome: session_id must be non-empty")
        manifest = msg["server_manifest"]
        _require(isinstance(manifest.get("actor"), dict), "welcome: server_manifest.actor must be an object")
        _require(isinstance(manifest.get("roles"), dict), "welcome: server_manifest.roles must be an object")
    elif mtype == "action":
        _require(msg["line"].strip() != "", "action: line must be non-empty")
        _require(msg["seq"] >= 1, "action: seq must be >= 1")
    elif mtype == "overlay":
        _require(msg["op"] in OVERLAY_OPS, f"overlay: op must be one of {sorted(OVERLAY_OPS)}")
    elif mtype == "status":
        _require(msg["state"] in STATUS_STATES, f"status: state must be one of {sorted(STATUS_STATES)}")
    elif mtype in ("audio_ul", "audio_dl"):
        _require(msg["sample_rate"] > 0, f"{mtype}: sample_rate must be > 0")
    elif mtype == "frame":
        _require(msg["display_id"].strip() != "", "frame: display_id must be non-empty")
        if "tiles" in msg:
            for tile in msg["tiles"]:
                _validate_rect(tile, "frame: each tile")
    elif mtype == "error":
        _require(msg["code"].strip() != "", "error: code must be non-empty")
        _require(msg["message"].strip() != "", "error: message must be non-empty")


def validate_message(obj: Any, direction: str | None = None) -> str:
    """Validate a message dict and return its type. Raises ProtocolError on violation."""
    if not isinstance(obj, dict):
        raise ProtocolError("message must be a JSON object")
    mtype = obj.get("type")
    if not isinstance(mtype, str) or mtype.strip() == "":
        raise ProtocolError("message is missing a non-empty string field 'type'")
    if mtype not in _SPECS:
        raise ProtocolError(f"unknown message type: {mtype!r}")
    if direction is not None:
        if direction == "c2s":
            allowed = CLIENT_TO_SERVER
        elif direction == "s2c":
            allowed = SERVER_TO_CLIENT
        else:
            raise ValueError("direction must be 'c2s', 's2c', or None")
        if mtype not in allowed:
            raise ProtocolError(f"message type {mtype!r} is not allowed in direction {direction!r}")
    for raw_name, ftype in _SPECS[mtype].items():
        required = not raw_name.endswith("?")
        name = raw_name[:-1] if not required else raw_name
        if name not in obj:
            if required:
                raise ProtocolError(f"{mtype}: missing required field '{name}'")
            continue
        if not _TYPE_CHECKS[ftype](obj[name]):
            raise ProtocolError(f"{mtype}: field '{name}' must be of type {ftype}")
    _semantic(mtype, obj)
    return mtype


def encode_message(msg: dict, direction: str | None = None) -> bytes:
    """Validate and serialize one NDJSON line (bytes ending with b'\\n')."""
    validate_message(msg, direction=direction)
    try:
        text = json.dumps(msg, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ProtocolError(f"message is not JSON-serializable: {exc}") from exc
    data = text.encode("utf-8") + b"\n"
    if len(data) > MAX_LINE_BYTES:
        raise ProtocolError(f"message exceeds {MAX_LINE_BYTES} bytes")
    return data


def decode_message(raw: str | bytes | bytearray, direction: str | None = None) -> dict:
    """Parse and validate one message from a single NDJSON line."""
    if isinstance(raw, str):
        data = raw.encode("utf-8")
    elif isinstance(raw, (bytes, bytearray)):
        data = bytes(raw)
    else:
        raise ProtocolError("message must be bytes or str")
    if len(data) > MAX_LINE_BYTES:
        raise ProtocolError(f"message exceeds {MAX_LINE_BYTES} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError(f"message is not valid UTF-8: {exc}") from exc
    text = text.strip()
    if not text:
        raise ProtocolError("empty message")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"invalid JSON: {exc.msg} (pos {exc.pos})") from exc
    validate_message(obj, direction=direction)
    return obj


class NDJSONDecoder:
    """Incremental newline-delimited JSON decoder for byte streams."""

    def __init__(self, max_line_bytes: int = MAX_LINE_BYTES, direction: str | None = None) -> None:
        if max_line_bytes < 1:
            raise ValueError("max_line_bytes must be >= 1")
        self._max_line_bytes = max_line_bytes
        self._direction = direction
        self._buf = bytearray()

    @property
    def pending_bytes(self) -> int:
        return len(self._buf)

    def feed(self, data: bytes) -> list[dict]:
        """Append bytes and return all complete messages now available."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("NDJSONDecoder.feed expects bytes")
        self._buf.extend(data)
        messages: list[dict] = []
        while True:
            newline = self._buf.find(b"\n")
            if newline == -1:
                if len(self._buf) > self._max_line_bytes:
                    raise ProtocolError(f"line exceeds {self._max_line_bytes} bytes without a newline")
                break
            if newline > self._max_line_bytes:
                raise ProtocolError(f"line exceeds {self._max_line_bytes} bytes")
            line = bytes(self._buf[:newline])
            del self._buf[: newline + 1]
            if not line.strip():
                continue
            messages.append(decode_message(line, direction=self._direction))
        return messages
