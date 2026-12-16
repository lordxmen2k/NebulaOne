"""Real-screen observation for the reference client (``--observe``).

On macOS, ``MacObserver`` asks System Events (through ``osascript``) for the
frontmost application, its windows, the focused UI element role, the text of
the focused text field/area (``focused_text``, so the actor can see that typing
worked) and the direct UI elements of the front window, then converts element
rects into normalized 0..1000 coordinates relative to the main display. The
result is sent to the server in a ``frame`` message's ``observation`` field so
the actor can plan against the real screen.

Requirements on macOS:
- Automation permission for the terminal app to control System Events
  (System Settings > Privacy & Security > Automation), and Accessibility
  permission for System Events to read UI elements.

Limitations: the accessibility depth is one level under the front window
(plus windows), it is a snapshot in time (no pixel analysis), and the AppleScript
bridge has not yet been verified on macOS hardware in this repository's test
environment. The output parser is pure Python and unit-tested.
"""

from __future__ import annotations

import math
import subprocess
import sys

__all__ = [
    "MacObserver",
    "OBSERVER_SCRIPT",
    "ObserverError",
    "frontmost_matches",
    "make_observer",
    "parse_observer_output",
]

MAX_OBSERVED_ELEMENTS = 80
MAX_FOCUSED_TEXT_CHARS = 240
TEXT_AX_ROLES = frozenset({"AXTextArea", "AXTextField", "AXSearchField"})

OBSERVER_SCRIPT = r'''
on clean(v)
    try
        if v is missing value then return ""
        return v as string
    on error
        return ""
    end try
end clean

on flat(v)
    set s to ""
    try
        set s to v as string
    on error
        return ""
    end try
    set AppleScript's text item delimiters to linefeed
    set parts to text items of s
    set AppleScript's text item delimiters to " "
    set s to parts as text
    set AppleScript's text item delimiters to return
    set parts to text items of s
    set AppleScript's text item delimiters to " "
    set s to parts as text
    set AppleScript's text item delimiters to "|"
    set parts to text items of s
    set AppleScript's text item delimiters to " "
    set s to parts as text
    set AppleScript's text item delimiters to ""
    if length of s > 240 then set s to text 1 thru 240 of s
    return s
end flat

set out to ""
tell application "System Events"
    set frontProc to first application process whose frontmost is true
    set frontName to my clean(name of frontProc)
    set out to out & "APP|" & frontName & linefeed
    set focusRole to ""
    set focusAx to ""
    set hasEl to false
    try
        set focusedEl to value of attribute "AXFocusedUIElement" of frontProc
        set hasEl to true
        set focusRole to my clean(role description of focusedEl)
        set focusAx to my clean(role of focusedEl)
    end try
    set out to out & "FOCUS|" & focusRole & "|" & focusAx & linefeed
    if hasEl then
        try
            if focusAx is "AXTextArea" or focusAx is "AXTextField" or focusAx is "AXSearchField" then
                set fv to value of attribute "AXValue" of focusedEl
                set out to out & "VAL|" & my flat(fv) & linefeed
            end if
        end try
    end if
    tell frontProc
        set nWins to 0
        try
            set nWins to count of windows
        end try
        if nWins > 0 then
            try
                set winList to every window
                repeat with w in winList
                    set wn to my clean(name of w)
                    set wpos to {0, 0}
                    set wsz to {0, 0}
                    try
                        set wpos to position of w
                    end try
                    try
                        set wsz to size of w
                    end try
                    set out to out & "WIN|" & wn & "|" & (item 1 of wpos) & "|" & (item 2 of wpos) & "|" & (item 1 of wsz) & "|" & (item 2 of wsz) & linefeed
                end repeat
            end try
            try
                set w1 to window 1
                set els to every UI element of w1
                set n to 0
                repeat with el in els
                    if n >= 60 then exit repeat
                    try
                        set er to my clean(role description of el)
                        set en to my clean(name of el)
                        set ep to position of el
                        set es to size of el
                        set out to out & "EL|" & er & "|" & en & "|" & (item 1 of ep) & "|" & (item 2 of ep) & "|" & (item 1 of es) & "|" & (item 2 of es) & linefeed
                        set n to n + 1
                    end try
                end repeat
            end try
        end if
    end tell
end tell
return out
'''


class ObserverError(RuntimeError):
    """The client cannot read the real screen on this machine."""


def _to_float(text: str) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _role_name(description: str) -> str:
    r = description.strip().lower()
    if "text" in r and ("area" in r or "field" in r or "entry" in r):
        return "text_area"
    if "pop up" in r or "popup" in r or "combo" in r or "dropdown" in r:
        return "popup"
    if "radio" in r:
        return "radio_button"
    if "checkbox" in r:
        return "checkbox"
    if "button" in r:
        return "button"
    if "menu" in r and "item" in r:
        return "menu_item"
    if "static text" in r:
        return "text"
    if "image" in r:
        return "image"
    if "slider" in r:
        return "slider"
    if "tab" in r:
        return "tab"
    cleaned = "_".join(r.split())
    return cleaned or "element"


def _normalize_rect(
    x: float, y: float, width: float, height: float, screen_w: float, screen_h: float
) -> list[int] | None:
    if width <= 0 or height <= 0:
        return None
    cx = x + width / 2.0
    cy = y + height / 2.0
    nx = round(cx / screen_w * 1000)
    ny = round(cy / screen_h * 1000)
    nx = max(0, min(1000, int(nx)))
    ny = max(0, min(1000, int(ny)))
    return [nx, ny]


def parse_observer_output(text: str, width_pt: float, height_pt: float) -> dict:
    """Turn the line-oriented osascript output into a client observation dict."""
    if not (math.isfinite(width_pt) and math.isfinite(height_pt)):
        raise ObserverError("display size must be finite")
    if width_pt <= 0 or height_pt <= 0:
        raise ObserverError("display size must be positive")
    state: dict = {
        "platform": "macos",
        "frontmost_app": "",
        "focused_role": "",
        "text_focus": False,
        "open_windows": [],
    }
    elements: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split("|")
        kind = parts[0].strip()
        if kind == "APP" and len(parts) >= 2:
            state["frontmost_app"] = parts[1].strip()
        elif kind == "FOCUS" and len(parts) >= 2:
            role = parts[1].strip()
            ax_role = parts[2].strip() if len(parts) >= 3 else ""
            state["focused_role"] = role or ax_role
            state["text_focus"] = _role_name(role) == "text_area" or ax_role in TEXT_AX_ROLES
        elif kind == "VAL" and len(parts) >= 2:
            value = " ".join(p.strip() for p in parts[1:]).strip()
            state["focused_text"] = value[:MAX_FOCUSED_TEXT_CHARS]
        elif kind == "WIN" and len(parts) >= 6:
            name = parts[1].strip()
            coords = [_to_float(p) for p in parts[2:6]]
            if any(v is None for v in coords):
                continue
            norm = _normalize_rect(*coords, width_pt, height_pt)  # type: ignore[arg-type]
            if norm is None:
                continue
            if name:
                state["open_windows"].append(name)
            if len(elements) < MAX_OBSERVED_ELEMENTS:
                elements.append({"role": "window", "name": name or "window", "norm": norm})
        elif kind == "EL" and len(parts) >= 7:
            description = parts[1].strip()
            name = parts[2].strip()
            coords = [_to_float(p) for p in parts[3:7]]
            if any(v is None for v in coords):
                continue
            norm = _normalize_rect(*coords, width_pt, height_pt)  # type: ignore[arg-type]
            if norm is None:
                continue
            if len(elements) < MAX_OBSERVED_ELEMENTS:
                elements.append({"role": _role_name(description), "name": name, "norm": norm})
    return {"state": state, "a11y": elements}


def _display_size_pt() -> tuple[float, float]:
    script = 'tell application "Finder" to get bounds of window of desktop'
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ObserverError(f"could not read display bounds via osascript: {exc}") from exc
    if proc.returncode != 0:
        raise ObserverError(
            "could not read display bounds: " + (proc.stderr.strip() or "osascript failed")
        )
    parts = [p.strip() for p in proc.stdout.strip().split(",")]
    if len(parts) != 4:
        raise ObserverError(f"unexpected desktop bounds output: {proc.stdout!r}")
    values = [_to_float(p) for p in parts]
    if any(v is None for v in values):
        raise ObserverError(f"unexpected desktop bounds output: {proc.stdout!r}")
    left, top, right, bottom = values  # type: ignore[misc]
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        raise ObserverError(f"invalid desktop bounds: {proc.stdout!r}")
    return width, height


class MacObserver:
    """Reads the frontmost app's accessibility snapshot through System Events."""

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise ObserverError(
                "--observe needs macOS (System Events via osascript); "
                f"this client is running on {sys.platform!r}"
            )
        self._size: tuple[float, float] | None = None

    def _display_size(self) -> tuple[float, float]:
        if self._size is None:
            self._size = _display_size_pt()
        return self._size

    def observe(self) -> dict:
        width, height = self._display_size()
        try:
            proc = subprocess.run(
                ["osascript", "-e", OBSERVER_SCRIPT],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ObserverError(f"osascript observation failed: {exc}") from exc
        if proc.returncode != 0:
            raise ObserverError(
                "System Events observation failed (grant Automation permission to your "
                "terminal for System Events): " + (proc.stderr.strip() or "osascript failed")
            )
        return parse_observer_output(proc.stdout, width, height)


def make_observer() -> MacObserver:
    """Create the real-screen observer, or raise ObserverError if unsupported."""
    if sys.platform != "darwin":
        raise ObserverError(
            "--observe needs macOS (System Events via osascript); "
            f"this client is running on {sys.platform!r}"
        )
    return MacObserver()


def frontmost_matches(requested: str, actual: str) -> bool:
    """True if ``actual`` (System Events process name) is the requested app."""
    a = requested.strip().lower()
    b = actual.strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    # Application display names can be longer than the process name:
    # "Visual Studio Code" runs as process "Code".
    words = [w for w in a.replace(".app", "").split() if w]
    return b in words
