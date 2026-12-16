"""NebulaOne action DSL (v0): compact, one action per line, streaming-friendly.

Supported lines:
  click <nx> <ny>        nx, ny are normalized integers 0..1000 (inclusive endpoints)
  dblclick <nx> <ny>
  move <nx> <ny>
  scroll up|down|left|right <count>     count is 1..100
  type "<json string>"                  e.g. type "Hello, Nebula"
  open "<json string>"                  e.g. open "Notes" (open or activate an app)
  key <combo>                           e.g. key ctrl+s, key enter
  wait <ms>                             ms is 0..60000
  done
"""

from __future__ import annotations

import json

SCROLL_DIRECTIONS = ("up", "down", "left", "right")


class ActionSyntaxError(ValueError):
    """An action line does not follow the NebulaOne DSL."""


def _coord(verb: str, token: str, axis: str) -> int:
    try:
        value = int(token)
    except ValueError as exc:
        raise ActionSyntaxError(f"{verb}: {axis} coordinate must be an integer, got {token!r}") from exc
    if not 0 <= value <= 1000:
        raise ActionSyntaxError(f"{verb}: {axis} coordinate must be 0..1000, got {value}")
    return value


def parse_action(line: str) -> dict:
    """Parse one action line into a dict. Raises ActionSyntaxError on bad input."""
    if not isinstance(line, str):
        raise ActionSyntaxError("action line must be a string")
    text = line.strip()
    if not text:
        raise ActionSyntaxError("empty action line")
    verb, _, rest = text.partition(" ")
    rest = rest.strip()

    if verb in ("click", "dblclick", "move"):
        parts = rest.split()
        if len(parts) != 2:
            raise ActionSyntaxError(f"{verb}: expected exactly 2 arguments (nx ny), got {len(parts)}")
        nx = _coord(verb, parts[0], "x")
        ny = _coord(verb, parts[1], "y")
        return {"verb": verb, "nx": nx, "ny": ny}

    if verb == "scroll":
        parts = rest.split()
        if len(parts) != 2:
            raise ActionSyntaxError("scroll: expected '<direction> <count>'")
        direction = parts[0]
        if direction not in SCROLL_DIRECTIONS:
            raise ActionSyntaxError(f"scroll: direction must be one of {SCROLL_DIRECTIONS}, got {direction!r}")
        try:
            count = int(parts[1])
        except ValueError as exc:
            raise ActionSyntaxError(f"scroll: count must be an integer, got {parts[1]!r}") from exc
        if not 1 <= count <= 100:
            raise ActionSyntaxError(f"scroll: count must be 1..100, got {count}")
        return {"verb": "scroll", "direction": direction, "count": count}

    if verb == "type":
        if len(rest) < 2 or not rest.startswith('"') or not rest.endswith('"'):
            raise ActionSyntaxError('type: text must be a double-quoted JSON string, e.g. type "Hello"')
        try:
            value = json.loads(rest)
        except json.JSONDecodeError as exc:
            raise ActionSyntaxError(f"type: invalid quoted string: {exc.msg}") from exc
        if not isinstance(value, str):
            raise ActionSyntaxError("type: text must decode to a string")
        return {"verb": "type", "text": value}

    if verb == "open":
        if len(rest) < 2 or not rest.startswith('"') or not rest.endswith('"'):
            raise ActionSyntaxError(
                'open: app name must be a double-quoted JSON string, e.g. open "Notes"'
            )
        try:
            value = json.loads(rest)
        except json.JSONDecodeError as exc:
            raise ActionSyntaxError(f"open: invalid quoted string: {exc.msg}") from exc
        if not isinstance(value, str) or not value.strip():
            raise ActionSyntaxError("open: app name must be a non-empty string")
        return {"verb": "open", "name": value.strip()}

    if verb == "key":
        if not rest or any(ch.isspace() for ch in rest):
            raise ActionSyntaxError("key: expected a single combo token like 'ctrl+s' or 'enter'")
        parts = rest.split("+")
        if any(part == "" for part in parts):
            raise ActionSyntaxError(f"key: malformed combo {rest!r}")
        return {"verb": "key", "combo": rest}

    if verb == "wait":
        try:
            ms = int(rest)
        except ValueError as exc:
            raise ActionSyntaxError(f"wait: milliseconds must be an integer, got {rest!r}") from exc
        if not 0 <= ms <= 60000:
            raise ActionSyntaxError(f"wait: milliseconds must be 0..60000, got {ms}")
        return {"verb": "wait", "ms": ms}

    if verb == "done":
        if rest:
            raise ActionSyntaxError("done: takes no arguments")
        return {"verb": "done"}

    raise ActionSyntaxError(f"unknown action verb: {verb!r}")
