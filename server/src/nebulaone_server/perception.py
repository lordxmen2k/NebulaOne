"""Changed-frame gate reference (mirrors client-macos Perception/FrameGate.swift).

Takes 32-bit BGRA frames (memory order B, G, R, A), row-major with a possibly
padded ``bytes_per_row``, and decides which fixed-size tiles changed since the
previous frame. Everything is integer math so the Python reference and the
Swift client produce identical results (fixtures/perception_cases.json).

Algorithm (v1):
- The frame is split into a grid of ``tile_size`` x ``tile_size`` pixel tiles;
  edge tiles are clipped to the frame. Tiles are ordered row-major.
- Each tile is split into 4 x 4 sub-blocks using exact integer boundaries
  ``edge(i) = (i * side) // 4`` for i in 0..4. Sub-blocks with zero area have
  signature (0, 0, 0).
- Each sub-block is sampled on a 4 x 4 lattice; sample k (0..3) along an axis
  of length ``n`` starts at offset ``((2 * k + 1) * n) // 8``.
- The signature of a sub-block is the mean of its 16 samples per channel:
  ``(sum + 8) // 16`` (round half up). Tile signature = 16 sub-blocks x (R, G, B)
  = 48 bytes.
- A tile is changed when any sub-block has
  ``|dR| + |dG| + |dB| >= threshold`` against the previous frame's signature.
- Changed fraction = changed tiles / total tiles. If the fraction is >=
  ``keyframe_fraction`` (or there is no previous frame after ``reset()``), the
  result is a keyframe: ``keyframe=True``, ``tiles=()``. The first frame's
  changed fraction is 1.0.
- The reference signature is always replaced by the current frame. If a frame
  arrives with different pixel dimensions than the previous frame, the
  previous signature is dropped and the frame is treated like a first frame.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SUB_GRID = 4
LATTICE = 4
SAMPLES_PER_SUBBLOCK = LATTICE * LATTICE
TILE_SIGNATURE_BYTES = SUB_GRID * SUB_GRID * 3
MAX_THRESHOLD = 255 * 3


class FrameError(ValueError):
    """A frame buffer or tile configuration is invalid."""


@dataclass(frozen=True)
class TileConfig:
    tile_size: int = 96
    threshold: int = 24
    keyframe_fraction: float = 0.5

    def __post_init__(self) -> None:
        if isinstance(self.tile_size, bool) or not isinstance(self.tile_size, int):
            raise ValueError("tile_size must be an integer")
        if self.tile_size < SUB_GRID:
            raise ValueError(f"tile_size must be >= {SUB_GRID}")
        if isinstance(self.threshold, bool) or not isinstance(self.threshold, int):
            raise ValueError("threshold must be an integer")
        if not 1 <= self.threshold <= MAX_THRESHOLD:
            raise ValueError(f"threshold must be in 1..{MAX_THRESHOLD}")
        if (
            isinstance(self.keyframe_fraction, bool)
            or not isinstance(self.keyframe_fraction, (int, float))
            or not math.isfinite(float(self.keyframe_fraction))
        ):
            raise ValueError("keyframe_fraction must be a finite number")
        if not 0.0 < float(self.keyframe_fraction) <= 1.0:
            raise ValueError("keyframe_fraction must be in (0, 1]")


@dataclass(frozen=True)
class GateResult:
    keyframe: bool
    tiles: tuple[tuple[int, int, int, int], ...]  # changed tile rects [x, y, w, h], display-local px
    changed_fraction: float


def _validate_frame(width: int, height: int, data: bytes | bytearray, bytes_per_row: int) -> None:
    if isinstance(width, bool) or not isinstance(width, int) or width < 1:
        raise FrameError("width must be a positive integer")
    if isinstance(height, bool) or not isinstance(height, int) or height < 1:
        raise FrameError("height must be a positive integer")
    if isinstance(bytes_per_row, bool) or not isinstance(bytes_per_row, int):
        raise FrameError("bytes_per_row must be an integer")
    if bytes_per_row < width * 4:
        raise FrameError(f"bytes_per_row {bytes_per_row} is smaller than width * 4 ({width * 4})")
    needed = (height - 1) * bytes_per_row + width * 4
    if len(data) < needed:
        raise FrameError(f"frame buffer needs at least {needed} bytes, got {len(data)}")


def tile_grid(width: int, height: int, tile_size: int) -> tuple[int, int]:
    """Number of tile columns and rows covering a frame."""
    return ((width + tile_size - 1) // tile_size, (height + tile_size - 1) // tile_size)


def _tile_signature(
    view: memoryview, tile_x: int, tile_y: int, tw: int, th: int, bytes_per_row: int
) -> bytes:
    sig = bytearray(TILE_SIGNATURE_BYTES)
    out = 0
    for sy in range(SUB_GRID):
        by0 = tile_y + (sy * th) // SUB_GRID
        by1 = tile_y + ((sy + 1) * th) // SUB_GRID
        bh = by1 - by0
        for sx in range(SUB_GRID):
            bx0 = tile_x + (sx * tw) // SUB_GRID
            bx1 = tile_x + ((sx + 1) * tw) // SUB_GRID
            bw = bx1 - bx0
            if bw <= 0 or bh <= 0:
                out += 3
                continue
            sum_r = sum_g = sum_b = 0
            for j in range(LATTICE):
                y = by0 + ((2 * j + 1) * bh) // (2 * LATTICE)
                row = y * bytes_per_row
                for i in range(LATTICE):
                    x = bx0 + ((2 * i + 1) * bw) // (2 * LATTICE)
                    p = row + x * 4
                    sum_b += view[p]
                    sum_g += view[p + 1]
                    sum_r += view[p + 2]
            sig[out] = (sum_r + 8) // SAMPLES_PER_SUBBLOCK
            sig[out + 1] = (sum_g + 8) // SAMPLES_PER_SUBBLOCK
            sig[out + 2] = (sum_b + 8) // SAMPLES_PER_SUBBLOCK
            out += 3
    return bytes(sig)


def frame_signature(
    width: int,
    height: int,
    data: bytes | bytearray,
    *,
    bytes_per_row: int | None = None,
    tile_size: int = 96,
) -> bytes:
    """Signature bytes for every tile of a frame (row-major tiles, 48 bytes each)."""
    stride = width * 4 if bytes_per_row is None else bytes_per_row
    _validate_frame(width, height, data, stride)
    if isinstance(tile_size, bool) or not isinstance(tile_size, int) or tile_size < SUB_GRID:
        raise FrameError(f"tile_size must be an integer >= {SUB_GRID}")
    view = memoryview(data).cast("B")
    cols, rows = tile_grid(width, height, tile_size)
    out = bytearray()
    for ty in range(rows):
        y0 = ty * tile_size
        th = min(tile_size, height - y0)
        for tx in range(cols):
            x0 = tx * tile_size
            tw = min(tile_size, width - x0)
            out += _tile_signature(view, x0, y0, tw, th, stride)
    return bytes(out)


class FrameGate:
    """Stateful changed-frame detector. Keeps only in-memory signatures."""

    def __init__(self, config: TileConfig | None = None) -> None:
        self.config = config if config is not None else TileConfig()
        self._previous: bytes | None = None
        self._dims: tuple[int, int] | None = None

    def reset(self) -> None:
        self._previous = None
        self._dims = None

    def evaluate(
        self,
        width: int,
        height: int,
        data: bytes | bytearray,
        *,
        bytes_per_row: int | None = None,
    ) -> GateResult:
        cfg = self.config
        stride = width * 4 if bytes_per_row is None else bytes_per_row
        _validate_frame(width, height, data, stride)
        cols, rows = tile_grid(width, height, cfg.tile_size)
        dims = (width, height)
        if self._dims is not None and self._dims != dims:
            # A resolution change invalidates the previous signatures.
            self._previous = None
        sig = frame_signature(
            width, height, data, bytes_per_row=stride, tile_size=cfg.tile_size
        )
        total = cols * rows
        previous = self._previous
        self._previous = sig
        self._dims = dims
        if previous is None:
            return GateResult(keyframe=True, tiles=(), changed_fraction=1.0)

        threshold = cfg.threshold
        changed: list[tuple[int, int, int, int]] = []
        sig_tile = TILE_SIGNATURE_BYTES
        for ty in range(rows):
            y0 = ty * cfg.tile_size
            th = min(cfg.tile_size, height - y0)
            for tx in range(cols):
                index = ty * cols + tx
                base = index * sig_tile
                tile_changed = False
                for s in range(SUB_GRID * SUB_GRID):
                    p = base + s * 3
                    delta = (
                        abs(sig[p] - previous[p])
                        + abs(sig[p + 1] - previous[p + 1])
                        + abs(sig[p + 2] - previous[p + 2])
                    )
                    if delta >= threshold:
                        tile_changed = True
                        break
                if tile_changed:
                    x0 = tx * cfg.tile_size
                    tw = min(cfg.tile_size, width - x0)
                    changed.append((x0, y0, tw, th))

        fraction = len(changed) / total
        if fraction >= float(cfg.keyframe_fraction):
            return GateResult(keyframe=True, tiles=(), changed_fraction=fraction)
        return GateResult(keyframe=False, tiles=tuple(changed), changed_fraction=fraction)
