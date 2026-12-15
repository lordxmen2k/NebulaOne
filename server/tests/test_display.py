import math
import unittest

from nebulaone_server.display import (
    Display,
    DisplayError,
    descriptor,
    display_at_point,
    global_pt,
    local_px,
    to_normalized,
)
from nebulaone_server.protocol import PROTOCOL_VERSION, validate_message
from nebulaone_server.virtual_desktop import VirtualDesktop


class DisplayValidationTests(unittest.TestCase):
    def test_rejects_bad_inputs(self):
        bad = [
            dict(id="", bounds_pt=(0, 0, 100, 100), scale=1.0),
            dict(id="   ", bounds_pt=(0, 0, 100, 100), scale=1.0),
            dict(id="main", bounds_pt=(0, 0, 0, 100), scale=1.0),
            dict(id="main", bounds_pt=(0, 0, 100, -1), scale=1.0),
            dict(id="main", bounds_pt=(0, 0, 100), scale=1.0),
            dict(id="main", bounds_pt=(0, 0, 100, 100), scale=0.0),
            dict(id="main", bounds_pt=(0, 0, 100, 100), scale=-2.0),
            dict(id="main", bounds_pt=(0, 0, math.nan, 100), scale=1.0),
            dict(id="main", bounds_pt=(0, 0, 100, math.inf), scale=1.0),
            dict(id="main", bounds_pt=(0, 0, 100, 100), scale=math.nan),
        ]
        for kwargs in bad:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(DisplayError):
                    Display(**kwargs)

    def test_bounds_px_is_display_local_pixel_size(self):
        d = Display("main", (0, 0, 1512, 982), 2.0)
        self.assertEqual(d.bounds_px, (0, 0, 3024, 1964))
        ext = Display("ext", (1512, 0, 2560, 1440), 1.0)
        # Pixel space is per-display: a second display's origin stays local (0, 0).
        self.assertEqual(ext.bounds_px, (0, 0, 2560, 1440))

    def test_bounds_px_rounds_half_to_even(self):
        self.assertEqual(Display("even", (0, 0, 100.25, 100.25), 2.0).bounds_px, (0, 0, 200, 200))
        self.assertEqual(Display("odd", (0, 0, 100.75, 100.75), 2.0).bounds_px, (0, 0, 202, 202))


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.single = Display("main", (0, 0, 1440, 900), 1.0)
        self.retina = Display("main", (0, 0, 1512, 982), 2.0)
        self.ext = Display("ext", (1512, 0, 2560, 1440), 1.0)

    def test_endpoints_map_to_first_and_last_pixel(self):
        self.assertEqual(local_px(self.single, 0, 0), (0, 0))
        self.assertEqual(local_px(self.single, 1000, 1000), (1439, 899))
        self.assertEqual(local_px(self.retina, 0, 0), (0, 0))
        self.assertEqual(local_px(self.retina, 1000, 1000), (3023, 1963))

    def test_rounding_is_half_to_even(self):
        d = Display("ties", (0, 0, 501, 501), 1.0)
        self.assertEqual(local_px(d, 1, 1), (0, 0))  # 0.5 -> 0
        self.assertEqual(local_px(d, 3, 3), (2, 2))  # 1.5 -> 2
        self.assertEqual(local_px(d, 5, 5), (2, 2))  # 2.5 -> 2
        self.assertEqual(local_px(d, 7, 7), (4, 4))  # 3.5 -> 4

    def test_global_point_uses_pixel_center_in_display_scale(self):
        self.assertEqual(global_pt(self.retina, 1000, 0), ((3023 + 0.5) / 2.0, 0.5 / 2.0))
        self.assertEqual(global_pt(self.retina, 0, 0), (0.25, 0.25))
        x, y = global_pt(self.ext, 0, 0)
        self.assertEqual(x, 1512.5)
        self.assertEqual(y, 0.5)

    def test_normalized_rejects_out_of_range_and_non_integers(self):
        for nx, ny in [(-1, 0), (0, 1001), (1000, -5)]:
            with self.subTest(nx=nx, ny=ny):
                with self.assertRaises(DisplayError):
                    local_px(self.single, nx, ny)
        with self.assertRaises(DisplayError):
            local_px(self.single, 1.5, 0)  # type: ignore[arg-type]
        with self.assertRaises(DisplayError):
            local_px(self.single, True, 0)  # bool is not a coordinate

    def test_to_normalized_roundtrips_and_clamps(self):
        for nx, ny in [(0, 0), (1, 1), (250, 750), (500, 500), (999, 999), (1000, 1000)]:
            px, py = local_px(self.retina, nx, ny)
            with self.subTest(nx=nx, ny=ny):
                self.assertEqual(to_normalized(self.retina, px, py), (nx, ny))
        self.assertEqual(to_normalized(self.single, -50, 99999), (0, 1000))

    def test_display_at_point_uses_global_points(self):
        left = Display("left", (-1920, 0, 1920, 1080), 1.0)
        displays = [left, self.retina, self.ext]
        self.assertEqual(display_at_point((-1920.0, 0.0), displays), "left")
        self.assertEqual(display_at_point((-0.25, 1079.5), displays), "left")
        self.assertEqual(display_at_point((0.0, 0.0), displays), "main")
        self.assertEqual(display_at_point((1511.75, 981.0), displays), "main")
        self.assertEqual(display_at_point((1512.0, 0.0), displays), "ext")
        self.assertEqual(display_at_point((4071.5, 1439.5), displays), "ext")
        self.assertIsNone(display_at_point((-1920.25, 10.0), displays))
        self.assertIsNone(display_at_point((0.0, 982.0), displays))
        self.assertIsNone(display_at_point((1e6, 1e6), displays))


class ConsistencyTests(unittest.TestCase):
    def test_matches_virtual_desktop_mapping_for_every_coordinate(self):
        desktop = VirtualDesktop()
        display = Display("main", (0, 0, desktop.width, desktop.height), 1.0)
        for nx in range(0, 1001, 7):
            self.assertEqual(local_px(display, nx, nx), desktop.norm_to_px(nx, nx))
        self.assertEqual(local_px(display, 1000, 1000), desktop.norm_to_px(1000, 1000))

    def test_descriptor_matches_hello_schema(self):
        d = Display("main", (0, 0, 1512, 982), 2.0)
        self.assertEqual(
            descriptor(d),
            {
                "id": "main",
                "bounds_pt": [0, 0, 1512, 982],
                "scale": 2.0,
                "bounds_px": [0, 0, 3024, 1964],
            },
        )
        hello = {
            "type": "hello",
            "proto_ver": PROTOCOL_VERSION,
            "client_id": "c1",
            "platform": "macos",
            "displays": [descriptor(d)],
            "capabilities": {"screen": True},
        }
        self.assertEqual(validate_message(hello, "c2s"), "hello")

    def test_descriptor_keeps_fractional_points(self):
        d = Display("odd", (-100.5, 0.25, 200, 100.75), 2.0)
        desc = descriptor(d)
        self.assertEqual(desc["bounds_pt"], [-100.5, 0.25, 200, 100.75])
        self.assertEqual(desc["bounds_px"], [0, 0, 400, 202])
        self.assertEqual(desc["scale"], 2.0)


if __name__ == "__main__":
    unittest.main()
