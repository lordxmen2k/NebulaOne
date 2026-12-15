import math
import unittest

from nebulaone_server.perception import (
    FrameError,
    FrameGate,
    GateResult,
    TileConfig,
    frame_signature,
)


def make_frame(width, height, fill=(40, 40, 60, 255), stride=None):
    """Packed (or padded) BGRA frame filled with one color. Returns (bytes, stride)."""
    b, g, r, a = fill
    row_stride = stride if stride is not None else width * 4
    buf = bytearray(row_stride * height)
    pixel = bytes((b, g, r, a))
    for y in range(height):
        row = y * row_stride
        for x in range(width):
            buf[row + x * 4 : row + x * 4 + 4] = pixel
    return buf, row_stride


def paint(buf, stride, x0, y0, x1, y1, color):
    """Fill rect [x0, x1) x [y0, y1) with color (B, G, R, A)."""
    b, g, r, a = color
    pixel = bytes((b, g, r, a))
    for y in range(y0, y1):
        row = y * stride
        for x in range(x0, x1):
            buf[row + x * 4 : row + x * 4 + 4] = pixel


class TileConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = TileConfig()
        self.assertEqual(cfg.tile_size, 96)
        self.assertEqual(cfg.threshold, 24)
        self.assertEqual(cfg.keyframe_fraction, 0.5)

    def test_rejects_bad_values(self):
        bad = [
            dict(tile_size=3),
            dict(tile_size=0),
            dict(threshold=0),
            dict(threshold=766),
            dict(keyframe_fraction=0.0),
            dict(keyframe_fraction=1.5),
            dict(keyframe_fraction=math.nan),
            dict(tile_size=True),
        ]
        for kwargs in bad:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    TileConfig(**kwargs)


class FrameValidationTests(unittest.TestCase):
    def setUp(self):
        self.gate = FrameGate(TileConfig(tile_size=16))

    def test_rejects_bad_frames(self):
        with self.assertRaises(FrameError):
            self.gate.evaluate(0, 10, b"")
        with self.assertRaises(FrameError):
            self.gate.evaluate(10, 0, b"")
        with self.assertRaises(FrameError):
            self.gate.evaluate(10, 10, b"\x00" * 40, bytes_per_row=39)
        with self.assertRaises(FrameError):
            self.gate.evaluate(10, 10, b"\x00" * 100)  # needs 400 bytes
        with self.assertRaises(FrameError):
            self.gate.evaluate(10, 10, b"\x00" * 400, bytes_per_row=0)


class GateBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.gate = FrameGate(TileConfig(tile_size=16, threshold=24, keyframe_fraction=0.5))
        self.width = 64
        self.height = 48  # 4 x 3 tiles of 16 px

    def test_first_frame_is_keyframe(self):
        buf, stride = make_frame(self.width, self.height)
        result = self.gate.evaluate(self.width, self.height, bytes(buf))
        self.assertEqual(result, GateResult(keyframe=True, tiles=(), changed_fraction=1.0))

    def test_identical_frame_reports_no_changes(self):
        buf, stride = make_frame(self.width, self.height)
        frame = bytes(buf)
        self.gate.evaluate(self.width, self.height, frame)
        result = self.gate.evaluate(self.width, self.height, frame)
        self.assertEqual(result, GateResult(keyframe=False, tiles=(), changed_fraction=0.0))

    def test_single_region_marks_overlapping_tiles_row_major(self):
        buf, stride = make_frame(self.width, self.height)
        self.gate.evaluate(self.width, self.height, bytes(buf))
        paint(buf, stride, 20, 20, 40, 32, (200, 200, 200, 255))
        result = self.gate.evaluate(self.width, self.height, bytes(buf))
        self.assertFalse(result.keyframe)
        self.assertEqual(result.tiles, ((16, 16, 16, 16), (32, 16, 16, 16)))
        self.assertAlmostEqual(result.changed_fraction, 2 / 12)

    def test_sub_threshold_change_is_ignored(self):
        buf, stride = make_frame(self.width, self.height)
        self.gate.evaluate(self.width, self.height, bytes(buf))
        # +5 on all channels -> delta 15 < 24
        paint(buf, stride, 0, 0, self.width, self.height, (45, 45, 65, 255))
        result = self.gate.evaluate(self.width, self.height, bytes(buf))
        self.assertFalse(result.keyframe)
        self.assertEqual(result.tiles, ())
        self.assertEqual(result.changed_fraction, 0.0)

    def test_threshold_boundary_is_inclusive(self):
        gate = FrameGate(TileConfig(tile_size=16, threshold=30, keyframe_fraction=0.5))
        buf, stride = make_frame(self.width, self.height, fill=(100, 100, 100, 255))
        gate.evaluate(self.width, self.height, bytes(buf))
        # tile (0, 0): +10 on every channel -> delta 30 == threshold -> changed
        paint(buf, stride, 0, 0, 16, 16, (110, 110, 110, 255))
        # tile (1, 0): +10, +10, +9 -> delta 29 < threshold -> unchanged
        paint(buf, stride, 16, 0, 32, 16, (110, 110, 109, 255))
        result = gate.evaluate(self.width, self.height, bytes(buf))
        self.assertFalse(result.keyframe)
        self.assertEqual(result.tiles, ((0, 0, 16, 16),))

    def test_alpha_only_change_is_ignored(self):
        buf, stride = make_frame(self.width, self.height)
        self.gate.evaluate(self.width, self.height, bytes(buf))
        paint(buf, stride, 0, 0, self.width, self.height, (40, 40, 60, 0))
        result = self.gate.evaluate(self.width, self.height, bytes(buf))
        self.assertEqual(result.tiles, ())

    def test_padded_rows_are_respected(self):
        packed, p_stride = make_frame(self.width, self.height)
        stride = self.width * 4 + 16
        padded = bytearray(stride * self.height)
        for y in range(self.height):
            padded[y * stride : y * stride + self.width * 4] = packed[
                y * p_stride : y * p_stride + self.width * 4
            ]
            padded[y * stride + self.width * 4 : y * stride + stride] = b"\xaa" * (
                stride - self.width * 4
            )
        self.gate.evaluate(self.width, self.height, bytes(padded), bytes_per_row=stride)
        # change padding only -> no change
        for y in range(self.height):
            padded[y * stride + self.width * 4 : y * stride + stride] = b"\x55" * (
                stride - self.width * 4
            )
        result = self.gate.evaluate(
            self.width, self.height, bytes(padded), bytes_per_row=stride
        )
        self.assertEqual(result.tiles, ())
        # change one tile in pixel data -> detected with padded stride
        paint(padded, stride, 48, 0, 64, 16, (240, 240, 240, 255))
        result = self.gate.evaluate(
            self.width, self.height, bytes(padded), bytes_per_row=stride
        )
        self.assertEqual(result.tiles, ((48, 0, 16, 16),))

    def test_edge_tiles_with_non_multiple_dimensions(self):
        gate = FrameGate(TileConfig(tile_size=16, threshold=24, keyframe_fraction=0.5))
        w, h = 50, 37  # 4 cols (16,16,16,2) x 3 rows (16,16,5)
        buf, stride = make_frame(w, h)
        gate.evaluate(w, h, bytes(buf))
        paint(buf, stride, 48, 33, 50, 37, (250, 250, 250, 255))
        result = gate.evaluate(w, h, bytes(buf))
        self.assertFalse(result.keyframe)
        self.assertEqual(result.tiles, ((48, 32, 2, 5),))
        self.assertAlmostEqual(result.changed_fraction, 1 / 12)

    def test_keyframe_when_changed_fraction_reaches_threshold(self):
        buf, stride = make_frame(self.width, self.height)
        self.gate.evaluate(self.width, self.height, bytes(buf))
        # top two tile rows = 8 of 12 tiles >= 0.5 -> keyframe
        paint(buf, stride, 0, 0, self.width, 32, (220, 220, 220, 255))
        result = self.gate.evaluate(self.width, self.height, bytes(buf))
        self.assertTrue(result.keyframe)
        self.assertEqual(result.tiles, ())
        self.assertAlmostEqual(result.changed_fraction, 8 / 12)

    def test_keyframe_updates_reference_signature(self):
        buf, stride = make_frame(self.width, self.height)
        frame_a = bytes(buf)
        paint(buf, stride, 0, 0, 16, 16, (200, 200, 200, 255))
        frame_b = bytes(buf)
        self.gate.evaluate(self.width, self.height, frame_a)
        first = self.gate.evaluate(self.width, self.height, frame_b)
        self.assertEqual(first.tiles, ((0, 0, 16, 16),))
        again = self.gate.evaluate(self.width, self.height, frame_b)
        self.assertEqual(again, GateResult(keyframe=False, tiles=(), changed_fraction=0.0))

    def test_reset_forces_keyframe(self):
        buf, stride = make_frame(self.width, self.height)
        frame = bytes(buf)
        self.gate.evaluate(self.width, self.height, frame)
        self.gate.reset()
        result = self.gate.evaluate(self.width, self.height, frame)
        self.assertTrue(result.keyframe)
        self.assertEqual(result.tiles, ())
        self.assertEqual(result.changed_fraction, 1.0)

    def test_resolution_change_forces_keyframe_even_with_same_tile_grid(self):
        # 64x48 and 50x37 both produce a 4x3 tile grid at tile_size 16.
        buf, _ = make_frame(self.width, self.height)
        self.gate.evaluate(self.width, self.height, bytes(buf))
        other, _ = make_frame(50, 37)
        result = self.gate.evaluate(50, 37, bytes(other))
        self.assertEqual(result, GateResult(keyframe=True, tiles=(), changed_fraction=1.0))

    def test_signature_layout_is_deterministic(self):
        buf, stride = make_frame(8, 8, fill=(10, 20, 30, 255))
        sig = frame_signature(8, 8, bytes(buf), bytes_per_row=stride, tile_size=4)
        self.assertEqual(len(sig), 4 * 48)
        # first sub-block of first tile: 4x4 sub-block (tile 4px / 4 = 1px each),
        # every sample is the pixel itself -> mean R=30, G=20, B=10
        self.assertEqual(sig[0:3], bytes((30, 20, 10)))
        # 8x8 frame with tile 4 -> 2x2 tiles, all identical
        self.assertEqual(sig[0:48], sig[48:96])


if __name__ == "__main__":
    unittest.main()
