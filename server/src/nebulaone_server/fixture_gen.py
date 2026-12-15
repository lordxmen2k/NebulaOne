"""Generate the shared cross-language fixtures under ``fixtures/``.

Usage (from the repo root):
    uv run python -m nebulaone_server.fixture_gen            # rewrite fixtures
    uv run python -m nebulaone_server.fixture_gen --check    # exit 1 if stale

The macOS Swift client's XCTest suite (client-macos/Tests/NebulaOneClientTests)
reads the same files, so the Python reference implementation and the Swift
client must agree on every case. The Python modules are the reference: fixtures
are derived from them, and ``server/tests/test_fixtures.py`` replays them.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path
from typing import Any

from .display import (
    Display,
    descriptor,
    display_at_point,
    global_pt,
    local_px,
    to_normalized,
)
from .perception import FrameGate, GateResult, TileConfig
from .protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
    decode_message,
    encode_message,
)

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures"
PROTOCOL_FIXTURE = "protocol_v1.json"
DISPLAY_FIXTURE = "display_cases.json"
PERCEPTION_FIXTURE = "perception_cases.json"


def _dump(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# protocol v1


def _protocol_messages() -> list[tuple[str, str, dict]]:
    hello_dual = {
        "type": "hello",
        "proto_ver": PROTOCOL_VERSION,
        "client_id": "mac-client-1",
        "platform": "macos",
        "displays": [
            {
                "id": "main",
                "bounds_pt": [0, 0, 1512, 982],
                "scale": 2.0,
                "bounds_px": [0, 0, 3024, 1964],
            },
            {
                "id": "ext",
                "bounds_pt": [1512, 0, 2560, 1440],
                "scale": 1.0,
                "bounds_px": [0, 0, 2560, 1440],
            },
        ],
        "capabilities": {
            "screen": True,
            "mic": True,
            "speaker": False,
            "input": True,
            "overlay": True,
            "a11y": True,
        },
    }
    hello_fractional = {
        "type": "hello",
        "proto_ver": PROTOCOL_VERSION,
        "client_id": "mac-client-2",
        "platform": "macos",
        "displays": [
            {
                "id": "odd",
                "bounds_pt": [-100.5, 0.25, 200, 100.75],
                "scale": 2.0,
                "bounds_px": [0, 0, 400, 202],
            }
        ],
        "capabilities": {"screen": True},
    }
    welcome = {
        "type": "welcome",
        "proto_ver": PROTOCOL_VERSION,
        "session_id": "abc123",
        "server_manifest": {
            "protocol": PROTOCOL_VERSION,
            "actor": {"model": "scripted-v0", "tier": "A", "runtime": "scripted (M0)"},
            "roles": {"actor": "local", "planner": "disabled", "asr": "cpu", "tts": "cpu"},
            "limits": {"max_actions_per_sec": 10},
        },
    }
    return [
        ("hello_dual_displays", "c2s", hello_dual),
        ("hello_fractional_points", "c2s", hello_fractional),
        (
            "frame_keyframe",
            "c2s",
            {
                "type": "frame",
                "ts": 1765800000123.5,
                "display_id": "main",
                "keyframe": True,
                "image_b64": "aGVsbG8=",
            },
        ),
        (
            "frame_tiles",
            "c2s",
            {
                "type": "frame",
                "ts": 1765800000200.0,
                "display_id": "main",
                "keyframe": False,
                "tiles": [[16, 16, 16, 16], [32, 16, 16, 16]],
            },
        ),
        ("frame_minimal", "c2s", {"type": "frame", "ts": 1.0, "display_id": "main"}),
        (
            "audio_ul",
            "c2s",
            {"type": "audio_ul", "ts": 2.0, "pcm_b64": "AAAA", "sample_rate": 16000},
        ),
        (
            "text_unicode",
            "c2s",
            {
                "type": "text",
                "ts": 3.25,
                "text": "Ouvre Notes et écris « héllo 世界 »\nligne deux",
            },
        ),
        ("user_takeover", "c2s", {"type": "user_takeover", "ts": 4.0}),
        (
            "confirm_response_allow",
            "c2s",
            {"type": "confirm_response", "request_id": "r1", "allow": True},
        ),
        (
            "confirm_response_deny",
            "c2s",
            {"type": "confirm_response", "request_id": "r1", "allow": False},
        ),
        ("ping_no_ts", "c2s", {"type": "ping"}),
        ("ping_ts", "c2s", {"type": "ping", "ts": 9.5}),
        ("stop_no_reason", "c2s", {"type": "stop"}),
        ("stop_reason", "c2s", {"type": "stop", "reason": "user pressed stop"}),
        ("welcome", "s2c", welcome),
        (
            "action_with_ts",
            "s2c",
            {"type": "action", "line": "click 573 145", "seq": 4, "ts": 1.0},
        ),
        (
            "action_no_ts",
            "s2c",
            {"type": "action", "line": 'type "Hello, Nebula"', "seq": 3},
        ),
        ("overlay_clear", "s2c", {"type": "overlay", "op": "clear"}),
        (
            "overlay_text",
            "s2c",
            {"type": "overlay", "op": "text", "payload": {"text": "hi", "x": 10, "y": 20}},
        ),
        (
            "overlay_draw",
            "s2c",
            {"type": "overlay", "op": "draw", "payload": {"points": [[1, 2], [3, 4]]}},
        ),
        (
            "audio_dl",
            "s2c",
            {"type": "audio_dl", "ts": 5.0, "pcm_b64": "BBBB", "sample_rate": 24000},
        ),
        (
            "confirm_request",
            "s2c",
            {
                "type": "confirm_request",
                "request_id": "r1",
                "verb": "delete",
                "description": "Delete 3 files",
            },
        ),
        (
            "status_idle_usage",
            "s2c",
            {
                "type": "status",
                "state": "idle",
                "model": "scripted-v0",
                "usage": {"task": "notes_hello", "steps": 4, "verified": True},
            },
        ),
        ("status_listening", "s2c", {"type": "status", "state": "listening"}),
        ("status_acting", "s2c", {"type": "status", "state": "acting", "model": "scripted-v0"}),
        ("status_paused", "s2c", {"type": "status", "state": "paused", "model": "scripted-v0"}),
        ("status_stopped", "s2c", {"type": "status", "state": "stopped", "model": "scripted-v0"}),
        ("stop_server_reason", "s2c", {"type": "stop", "reason": "safety"}),
        ("pong_with_ts", "s2c", {"type": "pong", "ts": 9.5}),
        ("pong_no_ts", "s2c", {"type": "pong"}),
        (
            "error",
            "s2c",
            {"type": "error", "code": "unknown_goal", "message": "no scripted task matches 'x'"},
        ),
    ]


def _invalid_protocol_lines() -> list[tuple[str, str, str]]:
    hello_ok = {
        "type": "hello",
        "proto_ver": PROTOCOL_VERSION,
        "client_id": "c1",
        "platform": "macos",
        "displays": [
            {"id": "main", "bounds_pt": [0, 0, 100, 100], "scale": 1.0, "bounds_px": [0, 0, 100, 100]}
        ],
        "capabilities": {"screen": True},
    }

    def hello_line(**overrides: Any) -> str:
        msg = json.loads(json.dumps(hello_ok))
        msg.update(overrides)
        return json.dumps(msg, separators=(",", ":"))

    def disp_line(display: dict) -> str:
        return hello_line(displays=[display])

    def m(**fields: Any) -> str:
        return json.dumps(fields, separators=(",", ":"))

    return [
        (
            "wrong_direction_action_c2s",
            "c2s",
            m(type="action", line="click 1 1", seq=1),
        ),
        ("wrong_direction_hello_s2c", "s2c", json.dumps(hello_ok, separators=(",", ":"))),
        (
            "wrong_direction_welcome_c2s",
            "c2s",
            m(
                type="welcome",
                proto_ver=1,
                session_id="s",
                server_manifest={"actor": {}, "roles": {}},
            ),
        ),
        ("missing_type", "c2s", m(proto_ver=1)),
        ("empty_type", "c2s", m(type="")),
        ("type_not_string", "c2s", m(type=5)),
        ("unknown_type", "c2s", m(type="nope")),
        ("invalid_json", "c2s", "{not json"),
        ("non_object_json", "c2s", "[1,2]"),
        ("empty_line", "c2s", "   "),
        ("action_missing_seq", "s2c", m(type="action", line="click 1 1")),
        ("action_missing_line", "s2c", m(type="action", seq=1)),
        ("action_blank_line", "s2c", m(type="action", line="   ", seq=1)),
        ("action_seq_zero", "s2c", m(type="action", line="click 1 1", seq=0)),
        ("action_seq_float", "s2c", m(type="action", line="click 1 1", seq=1.5)),
        (
            "status_bad_state",
            "s2c",
            m(type="status", state="bogus"),
        ),
        (
            "overlay_bad_op",
            "s2c",
            m(type="overlay", op="blink"),
        ),
        (
            "error_empty_code",
            "s2c",
            m(type="error", code="", message="x"),
        ),
        (
            "error_missing_message",
            "s2c",
            m(type="error", code="x"),
        ),
        (
            "pong_ts_string",
            "s2c",
            m(type="pong", ts="soon"),
        ),
        (
            "stop_reason_number",
            "c2s",
            m(type="stop", reason=5),
        ),
        (
            "confirm_allow_string",
            "c2s",
            m(type="confirm_response", request_id="r1", allow="yes"),
        ),
        (
            "audio_ul_rate_zero",
            "c2s",
            m(type="audio_ul", ts=1, pcm_b64="", sample_rate=0),
        ),
        (
            "audio_ul_rate_float",
            "c2s",
            m(type="audio_ul", ts=1, pcm_b64="", sample_rate=16000.0),
        ),
        ("text_ts_string", "c2s", m(type="text", ts="now", text="x")),
        ("text_missing_text", "c2s", m(type="text", ts=1)),
        ("text_bool_ts", "c2s", m(type="text", ts=True, text="x")),
        (
            "frame_tiles_bad_rect",
            "c2s",
            m(type="frame", ts=1, display_id="main", tiles=[[0, 0, 1]]),
        ),
        ("frame_missing_display", "c2s", m(type="frame", ts=1)),
        ("frame_empty_display", "c2s", m(type="frame", ts=1, display_id="  ")),
        (
            "frame_keyframe_not_bool",
            "c2s",
            m(type="frame", ts=1, display_id="main", keyframe=1),
        ),
        ("hello_no_displays", "c2s", hello_line(displays=[])),
        ("hello_proto_ver_zero", "c2s", hello_line(proto_ver=0)),
        ("hello_proto_ver_float", "c2s", hello_line(proto_ver=1.0)),
        ("hello_empty_client_id", "c2s", hello_line(client_id=" ")),
        ("hello_empty_platform", "c2s", hello_line(platform="")),
        ("hello_capability_not_bool", "c2s", hello_line(capabilities={"screen": "yes"})),
        (
            "hello_scale_zero",
            "c2s",
            disp_line({"id": "main", "bounds_pt": [0, 0, 1, 1], "scale": 0, "bounds_px": [0, 0, 1, 1]}),
        ),
        (
            "hello_display_id_empty",
            "c2s",
            disp_line({"id": "", "bounds_pt": [0, 0, 1, 1], "scale": 1, "bounds_px": [0, 0, 1, 1]}),
        ),
        (
            "hello_bounds_pt_len3",
            "c2s",
            disp_line({"id": "main", "bounds_pt": [0, 0, 1], "scale": 1, "bounds_px": [0, 0, 1, 1]}),
        ),
        (
            "hello_bounds_px_string",
            "c2s",
            disp_line({"id": "main", "bounds_pt": [0, 0, 1, 1], "scale": 1, "bounds_px": "nope"}),
        ),
        (
            "welcome_missing_session",
            "s2c",
            m(type="welcome", proto_ver=1, server_manifest={"actor": {}, "roles": {}}),
        ),
        (
            "welcome_bad_manifest",
            "s2c",
            m(type="welcome", proto_ver=1, session_id="s", server_manifest={"actor": [], "roles": {}}),
        ),
        (
            "welcome_manifest_no_roles",
            "s2c",
            m(type="welcome", proto_ver=1, session_id="s", server_manifest={"actor": {}}),
        ),
        (
            "welcome_proto_ver_zero",
            "s2c",
            m(type="welcome", proto_ver=0, session_id="s", server_manifest={"actor": {}, "roles": {}}),
        ),
    ]


def build_protocol_fixture() -> dict:
    cases: list[dict] = []
    for name, direction, msg in _protocol_messages():
        line = encode_message(msg, direction).decode("utf-8").rstrip("\n")
        decoded = decode_message(line, direction)
        if decoded != msg:
            raise AssertionError(f"valid fixture {name} does not round-trip")
        cases.append({"name": name, "direction": direction, "line": line, "valid": True})
    for name, direction, line in _invalid_protocol_lines():
        try:
            decode_message(line, direction)
        except ProtocolError:
            pass
        else:
            raise AssertionError(f"invalid fixture {name} was accepted")
        cases.append({"name": name, "direction": direction, "line": line, "valid": False})
    return {"protocol": PROTOCOL_VERSION, "cases": cases}


# ---------------------------------------------------------------------------
# display geometry


LAYOUTS: list[tuple[str, list[Display]]] = [
    ("single_1x", [Display("main", (0.0, 0.0, 1440.0, 900.0), 1.0)]),
    ("macbook_retina", [Display("main", (0.0, 0.0, 1512.0, 982.0), 2.0)]),
    (
        "dual_mixed_dpi",
        [
            Display("left", (-1920.0, 0.0, 1920.0, 1080.0), 1.0),
            Display("main", (0.0, 0.0, 1512.0, 982.0), 2.0),
            Display("ext", (1512.0, 0.0, 2560.0, 1440.0), 1.0),
        ],
    ),
    ("half_even_ties", [Display("ties", (0.0, 0.0, 501.0, 501.0), 1.0)]),
    ("fractional_points", [Display("odd", (-100.5, 0.25, 200.0, 100.75), 2.0)]),
]

MAPPING_POINTS: dict[str, list[tuple[str, int, int]]] = {
    "single_1x": [
        ("main", 0, 0),
        ("main", 1000, 1000),
        ("main", 500, 500),
        ("main", 1, 1),
        ("main", 999, 999),
        ("main", 250, 750),
    ],
    "macbook_retina": [
        ("main", 0, 0),
        ("main", 1000, 1000),
        ("main", 500, 500),
        ("main", 250, 750),
        ("main", 1, 1),
        ("main", 999, 999),
        ("main", 333, 667),
    ],
    "dual_mixed_dpi": [
        ("left", 0, 0),
        ("left", 1000, 1000),
        ("left", 500, 500),
        ("main", 0, 0),
        ("main", 1000, 1000),
        ("main", 500, 500),
        ("ext", 0, 0),
        ("ext", 1000, 1000),
        ("ext", 123, 456),
    ],
    "half_even_ties": [
        ("ties", 1, 1),
        ("ties", 3, 3),
        ("ties", 5, 5),
        ("ties", 7, 7),
        ("ties", 9, 9),
        ("ties", 0, 0),
        ("ties", 1000, 1000),
    ],
    "fractional_points": [
        ("odd", 0, 0),
        ("odd", 1000, 1000),
        ("odd", 500, 500),
        ("odd", 1, 1),
    ],
}

HIT_POINTS: dict[str, list[tuple[float, float]]] = {
    "single_1x": [(0.0, 0.0), (1439.5, 899.5), (1440.0, 0.0), (0.0, 900.0)],
    "dual_mixed_dpi": [
        (-1920.0, 0.0),
        (-0.25, 1079.5),
        (0.0, 0.0),
        (1511.75, 981.0),
        (1512.0, 0.0),
        (4071.5, 1439.5),
        (-1920.25, 10.0),
        (0.0, 982.0),
        (500000.0, 500000.0),
    ],
    "half_even_ties": [(501.0, 501.0), (500.9, 500.9), (0.0, 0.0)],
}


def build_display_fixture() -> dict:
    layouts: list[dict] = []
    mappings: list[dict] = []
    roundtrips: list[dict] = []
    hits: list[dict] = []
    for name, displays in LAYOUTS:
        by_id = {d.id: d for d in displays}
        layouts.append(
            {
                "name": name,
                "displays": [
                    {
                        "id": d.id,
                        "bounds_pt": descriptor(d)["bounds_pt"],
                        "scale": descriptor(d)["scale"],
                        "bounds_px": descriptor(d)["bounds_px"],
                    }
                    for d in displays
                ],
            }
        )
        for display_id, nx, ny in MAPPING_POINTS.get(name, []):
            d = by_id[display_id]
            lx, ly = local_px(d, nx, ny)
            gx, gy = global_pt(d, nx, ny)
            mappings.append(
                {
                    "layout": name,
                    "display": display_id,
                    "nx": nx,
                    "ny": ny,
                    "local_px": [lx, ly],
                    "global_pt": [gx, gy],
                }
            )
        for d in displays:
            _, _, w, h = d.bounds_px
            for px, py in [(0, 0), (w - 1, h - 1), (w // 2, h // 2), (-50, 1_000_000), (w + 100, -7)]:
                nx, ny = to_normalized(d, px, py)
                roundtrips.append(
                    {
                        "layout": name,
                        "display": d.id,
                        "local_px": [px, py],
                        "norm": [nx, ny],
                    }
                )
        for point in HIT_POINTS.get(name, []):
            hits.append(
                {
                    "layout": name,
                    "point_pt": [point[0], point[1]],
                    "display": display_at_point(point, displays),
                }
            )
    return {
        "layouts": layouts,
        "mappings": mappings,
        "roundtrips": roundtrips,
        "display_hits": hits,
    }


# ---------------------------------------------------------------------------
# perception / frame gate


def _solid(
    width: int,
    height: int,
    color: tuple[int, int, int, int] = (40, 40, 60, 255),
    stride: int | None = None,
    pad: int = 0xAA,
) -> tuple[bytearray, int]:
    """Solid BGRA frame. Returns (buffer, stride); row padding is filled with ``pad``."""
    b, g, r, a = color
    row_stride = stride if stride is not None else width * 4
    row = bytes((b, g, r, a)) * width + bytes((pad,)) * (row_stride - width * 4)
    return bytearray(row * height), row_stride


def _paint(
    buf: bytearray,
    stride: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: tuple[int, int, int, int],
) -> None:
    b, g, r, a = color
    pixel = bytes((b, g, r, a))
    for y in range(y0, y1):
        row = y * stride
        for x in range(x0, x1):
            buf[row + x * 4 : row + x * 4 + 4] = pixel


def _frames() -> dict[str, dict]:
    raw: dict[str, tuple[bytes, int, int, int]] = {}

    def add(name: str, buf: bytearray, width: int, height: int, stride: int) -> None:
        raw[name] = (bytes(buf), width, height, stride)

    base, s = _solid(64, 48)
    add("base_64x48", base, 64, 48, s)

    buf, s = _solid(64, 48)
    _paint(buf, s, 20, 20, 40, 32, (200, 200, 200, 255))
    add("region_20_20_40_32", buf, 64, 48, s)

    buf, s = _solid(64, 48, color=(45, 45, 65, 255))
    add("subtle_plus5", buf, 64, 48, s)

    buf, s = _solid(64, 48, color=(40, 40, 60, 0))
    add("alpha_only", buf, 64, 48, s)

    buf, s = _solid(64, 48)
    _paint(buf, s, 0, 0, 16, 16, (200, 200, 200, 255))
    add("tile0_changed", buf, 64, 48, s)

    buf, s = _solid(64, 48)
    _paint(buf, s, 0, 0, 32, 48, (220, 220, 220, 255))
    add("six_tiles_changed", buf, 64, 48, s)

    buf, s = _solid(64, 48)
    _paint(buf, s, 0, 0, 64, 32, (220, 220, 220, 255))
    add("eight_tiles_changed", buf, 64, 48, s)

    buf, s = _solid(64, 48, color=(100, 100, 100, 255))
    add("threshold_base", buf, 64, 48, s)

    buf, s = _solid(64, 48, color=(100, 100, 100, 255))
    _paint(buf, s, 0, 0, 16, 16, (110, 110, 110, 255))
    _paint(buf, s, 16, 0, 32, 16, (110, 110, 109, 255))
    add("threshold_boundary", buf, 64, 48, s)

    buf, s = _solid(50, 37, color=(30, 30, 30, 255))
    add("edge_base_50x37", buf, 50, 37, s)

    buf, s = _solid(50, 37, color=(30, 30, 30, 255))
    _paint(buf, s, 48, 33, 50, 37, (250, 250, 250, 255))
    add("edge_change_50x37", buf, 50, 37, s)

    buf, s = _solid(64, 48, stride=272, pad=0xAA)
    add("stride_pad_a", buf, 64, 48, s)

    buf, s = _solid(64, 48, stride=272, pad=0x55)
    add("stride_pad_b", buf, 64, 48, s)

    buf, s = _solid(64, 48, stride=272, pad=0xAA)
    _paint(buf, s, 48, 0, 64, 16, (240, 240, 240, 255))
    add("stride_change_tile3", buf, 64, 48, s)

    return {
        name: {
            "width": width,
            "height": height,
            "stride": stride,
            "bgra_b64": base64.b64encode(data).decode("ascii"),
        }
        for name, (data, width, height, stride) in raw.items()
    }


def _case(
    name: str,
    config: dict,
    frames: dict[str, dict],
    steps: list[dict],
) -> dict:
    """Replay a case through the reference gate to produce its expectations."""

    def build_frame(frame_name: str) -> tuple[dict, bytes]:
        spec = frames[frame_name]
        data = base64.b64decode(spec["bgra_b64"])
        return spec, data

    gate = FrameGate(TileConfig(**config))
    out_steps: list[dict] = []
    for step in steps:
        if step["op"] == "reset":
            gate.reset()
            out_steps.append({"op": "reset"})
            continue
        spec, data = build_frame(step["frame"])
        result: GateResult = gate.evaluate(
            spec["width"], spec["height"], data, bytes_per_row=spec["stride"]
        )
        out_steps.append(
            {
                "op": "evaluate",
                "frame": step["frame"],
                "expect": {
                    "keyframe": result.keyframe,
                    "tiles": [list(t) for t in result.tiles],
                    "changed_fraction": result.changed_fraction,
                },
            }
        )
    return {"name": name, "config": config, "steps": out_steps}


def build_perception_fixture() -> dict:
    frames = _frames()
    default_cfg = {"tile_size": 16, "threshold": 24, "keyframe_fraction": 0.5}
    threshold_cfg = {"tile_size": 16, "threshold": 30, "keyframe_fraction": 0.5}
    cases = [
        _case(
            "first_frame_is_keyframe",
            default_cfg,
            frames,
            [{"op": "evaluate", "frame": "base_64x48"}],
        ),
        _case(
            "identical_frames",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "base_64x48"},
            ],
        ),
        _case(
            "single_tile_change",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "tile0_changed"},
            ],
        ),
        _case(
            "region_spans_two_tiles",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "region_20_20_40_32"},
            ],
        ),
        _case(
            "sub_threshold_ignored",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "subtle_plus5"},
            ],
        ),
        _case(
            "alpha_only_ignored",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "alpha_only"},
            ],
        ),
        _case(
            "exact_half_triggers_keyframe",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "six_tiles_changed"},
            ],
        ),
        _case(
            "above_half_triggers_keyframe",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "eight_tiles_changed"},
            ],
        ),
        _case(
            "keyframe_updates_reference",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "tile0_changed"},
                {"op": "evaluate", "frame": "tile0_changed"},
            ],
        ),
        _case(
            "reset_forces_keyframe",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "reset"},
                {"op": "evaluate", "frame": "base_64x48"},
            ],
        ),
        _case(
            "threshold_boundary_inclusive",
            threshold_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "threshold_base"},
                {"op": "evaluate", "frame": "threshold_boundary"},
            ],
        ),
        _case(
            "edge_tiles_50x37",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "edge_base_50x37"},
                {"op": "evaluate", "frame": "edge_change_50x37"},
            ],
        ),
        _case(
            "resolution_change_forces_keyframe",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "base_64x48"},
                {"op": "evaluate", "frame": "edge_base_50x37"},
            ],
        ),
        _case(
            "padded_stride_ignores_padding",
            default_cfg,
            frames,
            [
                {"op": "evaluate", "frame": "stride_pad_a"},
                {"op": "evaluate", "frame": "stride_pad_b"},
                {"op": "evaluate", "frame": "stride_change_tile3"},
            ],
        ),
    ]
    return {"frames": frames, "cases": cases}


# ---------------------------------------------------------------------------
# rendering / CLI


def render_all() -> dict[str, str]:
    """Return {filename: exact file text} for every generated fixture."""
    return {
        PROTOCOL_FIXTURE: _dump(build_protocol_fixture()),
        DISPLAY_FIXTURE: _dump(build_display_fixture()),
        PERCEPTION_FIXTURE: _dump(build_perception_fixture()),
    }


def write_all(directory: Path = FIXTURES_DIR) -> list[str]:
    directory.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for name, text in render_all().items():
        path = directory / name
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(str(path))
    return written


def check_all(directory: Path = FIXTURES_DIR) -> list[str]:
    """Return a list of problems; empty means the fixtures are current."""
    problems: list[str] = []
    for name, text in render_all().items():
        path = directory / name
        if not path.exists():
            problems.append(f"{name}: missing")
            continue
        current = path.read_text(encoding="utf-8")
        if current != text:
            problems.append(f"{name}: stale (run: uv run python -m nebulaone_server.fixture_gen)")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nebulaone-server.fixture_gen",
        description="Generate or check the shared cross-language fixtures.",
    )
    parser.add_argument("--check", action="store_true", help="verify fixtures are current; do not write")
    parser.add_argument("--out", default=str(FIXTURES_DIR), help="fixture directory (default: repo fixtures/)")
    args = parser.parse_args(argv)
    out_dir = Path(args.out)
    if args.check:
        problems = check_all(out_dir)
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1
        print(f"fixtures up to date in {out_dir}")
        return 0
    for path in write_all(out_dir):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
