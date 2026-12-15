# fixtures/

Language-neutral contract cases shared by the Python reference implementation
(`server/src/nebulaone_server/`) and the Swift client
(`client-macos/`). Both test suites replay the same files, so protocol,
coordinate mapping and frame-gate behaviour cannot drift between the two sides.

The **Python modules are the reference**: fixtures are derived from them by
`nebulaone_server.fixture_gen`, `server/tests/test_fixtures.py` replays every
case, and the Swift XCTest suite replays the same cases via `#filePath`-relative
paths (`<repo>/fixtures/...`).

## Files

| File | Contents |
|---|---|
| `protocol_v1.json` | `{"protocol": 1, "cases": [{"name", "direction": "c2s"\|"s2c", "line", "valid"}]}`. A valid line decodes with that direction and re-encodes to semantically identical JSON. An invalid line must be rejected. Valid cases cover every message type in both directions. |
| `display_cases.json` | `layouts` (displays + descriptors), `mappings` (normalized → local px and global pt), `roundtrips` (local px → normalized, clamped), `display_hits` (global point → display id). |
| `perception_cases.json` | `frames` (`width`, `height`, `stride`, `bgra_b64`) and `cases` (`config`, `steps`: `evaluate` with expected `keyframe` / `tiles` / `changed_fraction`, or `reset`). |

## Conventions

- Rects are `[x, y, w, h]`.
- `bounds_pt` is in **global points**: origin at the top-left of the primary
  display, y growing downward (Quartz global space). Points are the only
  globally consistent space across mixed-DPI displays.
- `bounds_px` is **display-local**: `[0, 0, round(w_pt * scale), round(h_pt * scale)]`.
  Pixel space is never compared across displays of different scale.
- All rounding is **round-half-to-even** (Python `round`, Swift
  `.rounded(.toNearestOrEven)`).
- Normalized action coordinates are integers `0..1000` inclusive per axis:
  `local_px = round_half_even(norm * (size_px - 1) / 1000)`, and
  `global_pt = bounds_pt.origin + (local_px + 0.5) / scale`.
- Frame bytes are 32-bit BGRA (memory order B, G, R, A), row-major, with
  `stride >= width * 4`; row padding is ignored. Tile rects in `frame.tiles`
  and gate results are display-local pixel rects.
- The frame gate uses integer math only: 4×4 sub-blocks per tile, a 4×4
  sample lattice per sub-block, signatures as round-half-up channel means,
  inclusive `|dR| + |dG| + |dB| >= threshold`, keyframe when
  `changed_tiles / total_tiles >= keyframe_fraction`.

## Regenerating

```powershell
uv run python -m nebulaone_server.fixture_gen            # rewrite fixtures
uv run python -m nebulaone_server.fixture_gen --check    # exit 1 if stale
```

To change the contract: edit the Python reference module and its unit tests
first, regenerate the fixtures, then update the Swift client until
`swift test` passes again.
