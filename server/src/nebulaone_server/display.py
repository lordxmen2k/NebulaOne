"""Multi-display coordinate mapping reference (mirrors client-macos DisplayGeometry.swift).

Conventions (shared with the macOS Swift client and fixtures/display_cases.json):

- Display rects are [x, y, w, h] in global *points*: origin at the top-left of
  the primary display, y growing downward (Quartz global space). Points are the
  only globally consistent space across mixed-DPI displays.
- ``bounds_px`` is the display-local pixel rect ``[0, 0, w_px, h_px]`` where
  ``w_px = round(w_pt * scale)`` and ``h_px = round(h_pt * scale)`` with
  round-half-to-even. Pixel space is per-display and never compared across
  displays of different scale.
- Actions use normalized integer coordinates 0..1000 inclusive per axis, local
  to one display: ``local_px = round_half_even(norm * (size_px - 1) / 1000)``.
- ``global_pt`` maps a normalized coordinate to the global point at the center
  of the target pixel: ``bounds_pt.origin + (local_px + 0.5) / scale``. This is
  the coordinate space of macOS event injection.
- ``to_normalized`` is the inverse of ``local_px`` and clamps to 0..1000.

All rounding is round-half-to-even (Python ``round`` / Swift
``.rounded(.toNearestOrEven)``) so both implementations agree bit for bit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


class DisplayError(ValueError):
    """A display description or coordinate is invalid."""


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clean_number(value: float) -> int | float:
    """Emit integral floats as ints so JSON output is tidy and deterministic."""
    if float(value).is_integer():
        return int(value)
    return float(value)


@dataclass(frozen=True)
class Display:
    id: str
    bounds_pt: tuple[float, float, float, float]
    scale: float

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or self.id.strip() == "":
            raise DisplayError("display id must be a non-empty string")
        bounds = self.bounds_pt
        if not isinstance(bounds, (tuple, list)) or len(bounds) != 4:
            raise DisplayError("bounds_pt must be 4 numbers: (x, y, w, h)")
        if not all(_is_number(v) for v in bounds):
            raise DisplayError("bounds_pt values must be finite numbers")
        if float(bounds[2]) <= 0 or float(bounds[3]) <= 0:
            raise DisplayError("bounds_pt width and height must be > 0")
        if not _is_number(self.scale) or float(self.scale) <= 0:
            raise DisplayError("scale must be a finite number > 0")
        object.__setattr__(
            self, "bounds_pt", tuple(float(v) for v in bounds)  # type: ignore[arg-type]
        )
        object.__setattr__(self, "scale", float(self.scale))

    @property
    def bounds_px(self) -> tuple[int, int, int, int]:
        """Display-local pixel rect [0, 0, w_px, h_px]."""
        _, _, w, h = self.bounds_pt
        s = self.scale
        return (0, 0, round(w * s), round(h * s))


def _check_coordinate(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DisplayError(f"{name} must be an integer in 0..1000")
    if not 0 <= value <= 1000:
        raise DisplayError(f"{name} must be in 0..1000, got {value}")
    return value


def local_px(display: Display, nx: int, ny: int) -> tuple[int, int]:
    """Normalized 0..1000 -> display-local pixel index."""
    _check_coordinate(nx, "nx")
    _check_coordinate(ny, "ny")
    _, _, w, h = display.bounds_px
    return (
        round(nx * (w - 1) / 1000),
        round(ny * (h - 1) / 1000),
    )


def global_pt(display: Display, nx: int, ny: int) -> tuple[float, float]:
    """Normalized 0..1000 -> global points at the center of the target pixel."""
    px, py = local_px(display, nx, ny)
    x, y, _, _ = display.bounds_pt
    s = display.scale
    return (x + (px + 0.5) / s, y + (py + 0.5) / s)


def to_normalized(display: Display, px: int, py: int) -> tuple[int, int]:
    """Display-local pixel -> normalized 0..1000 (clamped to the valid range)."""
    _, _, w, h = display.bounds_px
    nx = round(px * 1000 / (w - 1))
    ny = round(py * 1000 / (h - 1))
    return (max(0, min(1000, nx)), max(0, min(1000, ny)))


def display_at_point(point_pt: tuple[float, float], displays: list[Display]) -> str | None:
    """Id of the display whose global point bounds contain a point, if any."""
    px, py = point_pt
    for display in displays:
        x, y, w, h = display.bounds_pt
        if x <= px < x + w and y <= py < y + h:
            return display.id
    return None


def descriptor(display: Display) -> dict[str, Any]:
    """hello.displays[] entry for this display (protocol v1)."""
    bx, by, bw, bh = display.bounds_pt
    px, py, pw, ph = display.bounds_px
    return {
        "id": display.id,
        "bounds_pt": [_clean_number(bx), _clean_number(by), _clean_number(bw), _clean_number(bh)],
        "scale": _clean_number(display.scale),
        "bounds_px": [px, py, pw, ph],
    }
