import base64
import json
import unittest
from pathlib import Path

from nebulaone_server import fixture_gen
from nebulaone_server.display import (
    Display,
    descriptor,
    display_at_point,
    global_pt,
    local_px,
    to_normalized,
)
from nebulaone_server.perception import FrameGate, TileConfig
from nebulaone_server.protocol import (
    ALL_MESSAGE_TYPES,
    PROTOCOL_VERSION,
    ProtocolError,
    decode_message,
    encode_message,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FixtureFilesTests(unittest.TestCase):
    def test_fixtures_match_generator(self):
        rendered = fixture_gen.render_all()
        for name, expected in rendered.items():
            with self.subTest(name=name):
                path = FIXTURES / name
                self.assertTrue(path.exists(), f"missing fixture {path}")
                self.assertEqual(path.read_text(encoding="utf-8"), expected)

    def test_check_all_reports_clean(self):
        self.assertEqual(fixture_gen.check_all(FIXTURES), [])


class ProtocolFixtureTests(unittest.TestCase):
    def setUp(self):
        self.fixture = load(fixture_gen.PROTOCOL_FIXTURE)
        self.assertEqual(self.fixture["protocol"], PROTOCOL_VERSION)

    def test_valid_cases_decode_and_reencode(self):
        for case in self.fixture["cases"]:
            if not case["valid"]:
                continue
            with self.subTest(case=case["name"]):
                msg = decode_message(case["line"], case["direction"])
                raw = encode_message(msg, case["direction"]).decode("utf-8").rstrip("\n")
                self.assertEqual(json.loads(raw), json.loads(case["line"]))

    def test_invalid_cases_are_rejected(self):
        for case in self.fixture["cases"]:
            if case["valid"]:
                continue
            with self.subTest(case=case["name"]):
                with self.assertRaises(ProtocolError):
                    decode_message(case["line"], case["direction"])

    def test_valid_cases_cover_every_message_type(self):
        seen = {
            json.loads(case["line"])["type"]
            for case in self.fixture["cases"]
            if case["valid"]
        }
        self.assertEqual(seen, set(ALL_MESSAGE_TYPES))

    def test_both_directions_have_valid_cases(self):
        directions = {
            case["direction"] for case in self.fixture["cases"] if case["valid"]
        }
        self.assertEqual(directions, {"c2s", "s2c"})


class DisplayFixtureTests(unittest.TestCase):
    def setUp(self):
        self.fixture = load(fixture_gen.DISPLAY_FIXTURE)
        self.layouts = {}
        for layout in self.fixture["layouts"]:
            displays = [
                Display(entry["id"], tuple(entry["bounds_pt"]), entry["scale"])
                for entry in layout["displays"]
            ]
            self.layouts[layout["name"]] = (layout["displays"], displays)

    def test_layout_descriptors_match(self):
        for name, (entries, displays) in self.layouts.items():
            for entry, display in zip(entries, displays):
                with self.subTest(layout=name, display=entry["id"]):
                    self.assertEqual(descriptor(display), entry)

    def test_mappings_match(self):
        for case in self.fixture["mappings"]:
            _, displays = self.layouts[case["layout"]]
            display = {d.id: d for d in displays}[case["display"]]
            with self.subTest(case=case):
                self.assertEqual(
                    list(local_px(display, case["nx"], case["ny"])), case["local_px"]
                )
                self.assertEqual(
                    list(global_pt(display, case["nx"], case["ny"])), case["global_pt"]
                )

    def test_roundtrips_match(self):
        for case in self.fixture["roundtrips"]:
            _, displays = self.layouts[case["layout"]]
            display = {d.id: d for d in displays}[case["display"]]
            with self.subTest(case=case):
                self.assertEqual(
                    list(to_normalized(display, *case["local_px"])), case["norm"]
                )

    def test_display_hits_match(self):
        for case in self.fixture["display_hits"]:
            _, displays = self.layouts[case["layout"]]
            with self.subTest(case=case):
                self.assertEqual(
                    display_at_point(tuple(case["point_pt"]), displays), case["display"]
                )


class PerceptionFixtureTests(unittest.TestCase):
    def setUp(self):
        self.fixture = load(fixture_gen.PERCEPTION_FIXTURE)

    def _frame(self, name):
        spec = self.fixture["frames"][name]
        data = base64.b64decode(spec["bgra_b64"])
        self.assertEqual(len(data), spec["stride"] * spec["height"])
        return spec, data

    def test_cases_replay_against_reference_gate(self):
        for case in self.fixture["cases"]:
            with self.subTest(case=case["name"]):
                gate = FrameGate(TileConfig(**case["config"]))
                for index, step in enumerate(case["steps"]):
                    if step["op"] == "reset":
                        gate.reset()
                        continue
                    self.assertEqual(step["op"], "evaluate")
                    spec, data = self._frame(step["frame"])
                    result = gate.evaluate(
                        spec["width"],
                        spec["height"],
                        data,
                        bytes_per_row=spec["stride"],
                    )
                    expect = step["expect"]
                    self.assertEqual(result.keyframe, expect["keyframe"], f"step {index}")
                    self.assertEqual(
                        [list(t) for t in result.tiles], expect["tiles"], f"step {index}"
                    )
                    self.assertAlmostEqual(
                        result.changed_fraction, expect["changed_fraction"], places=12
                    )

    def test_fixture_exercises_both_outcomes(self):
        results = [
            step["expect"]
            for case in self.fixture["cases"]
            for step in case["steps"]
            if step["op"] == "evaluate"
        ]
        self.assertTrue(any(r["keyframe"] for r in results))
        self.assertTrue(any(not r["keyframe"] and r["tiles"] for r in results))
        self.assertTrue(any(not r["keyframe"] and not r["tiles"] for r in results))

    def test_padded_frames_have_padding_bytes_outside_pixels(self):
        spec, data = self._frame("stride_pad_a")
        self.assertEqual(spec["stride"], 272)
        self.assertEqual(data[256:272], b"\xaa" * 16)
        self.assertEqual(data[0:4], bytes((40, 40, 60, 255)))


if __name__ == "__main__":
    unittest.main()
