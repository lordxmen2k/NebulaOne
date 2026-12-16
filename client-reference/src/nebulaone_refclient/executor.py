"""Action executor for the reference client (real mouse/keyboard input).

Opt-in via ``nebulaone-refclient --execute``. Action lines received from the
server are parsed with the shared DSL and applied to the local screen:

- macOS: ``QuartzDriver`` posts CoreGraphics events through ``ctypes`` (stdlib
  only, no PyObjC). Requires Accessibility permission for the terminal/app.
- Other platforms: ``make_driver()`` raises ``ExecutorError``; nothing is
  injected.

Coordinates arrive normalized 0..1000 and are mapped to global display points
with ``nebulaone_server.display.global_pt`` (the same mapping the Swift client
uses), using the main display's point size and pixel size from CoreGraphics.

Safety model for now: execution only happens when the user passes ``--execute``,
and the server's actor still observes its virtual desktop, so coordinates come
from the simulation, not from this Mac's real screen. Treat ``--execute`` as a
development/demo switch, not a finished control loop.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from nebulaone_server.display import Display, global_pt
from nebulaone_server.dsl import ActionSyntaxError, parse_action

__all__ = [
    "ActionExecutor",
    "ExecutorError",
    "InputDriver",
    "MODIFIER_FLAGS",
    "KEYCODES",
    "QuartzDriver",
    "make_driver",
    "parse_key_combo",
]


class ExecutorError(RuntimeError):
    """The executor cannot perform an action on this machine."""


@dataclass(frozen=True)
class KeySpec:
    flags: int
    keycode: int


# macOS virtual keycodes (Carbon/HIToolbox), US layout.
KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33,
    "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
    ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "return": 36, "enter": 36, "tab": 48, "space": 49,
    "delete": 51, "backspace": 51, "forwarddelete": 117,
    "esc": 53, "escape": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}

MODIFIER_FLAGS: dict[str, int] = {
    "cmd": 0x00100000,
    "command": 0x00100000,
    "ctrl": 0x00040000,
    "control": 0x00040000,
    "alt": 0x00080000,
    "option": 0x00080000,
    "opt": 0x00080000,
    "shift": 0x00020000,
}


def parse_key_combo(combo: str) -> KeySpec:
    """Resolve a DSL combo such as ``ctrl+s`` or ``enter`` to flags + keycode."""
    parts = combo.split("+")
    if any(part == "" for part in parts):
        raise ExecutorError(f"malformed key combo: {combo!r}")
    flags = 0
    for mod in parts[:-1]:
        mask = MODIFIER_FLAGS.get(mod.lower())
        if mask is None:
            raise ExecutorError(f"unknown modifier {mod!r} in key combo {combo!r}")
        flags |= mask
    key = parts[-1].lower()
    keycode = KEYCODES.get(key)
    if keycode is None:
        raise ExecutorError(f"unknown key {parts[-1]!r} in key combo {combo!r}")
    return KeySpec(flags=flags, keycode=keycode)


@runtime_checkable
class InputDriver(Protocol):
    """Platform-specific primitive input operations (global display points)."""

    def display(self) -> Display: ...

    def pointer_move(self, x: float, y: float) -> None: ...

    def pointer_click(self, x: float, y: float, clicks: int) -> None: ...

    def scroll(self, direction: str, count: int) -> None: ...

    def type_text(self, text: str) -> None: ...

    def open_app(self, name: str) -> None: ...

    def key(self, combo: str) -> KeySpec: ...

    def wait(self, ms: int) -> None: ...


class ActionExecutor:
    """Applies parsed DSL actions through an ``InputDriver``."""

    def __init__(self, driver: InputDriver) -> None:
        self.driver = driver

    def execute_line(self, line: str) -> dict[str, Any]:
        """Parse and execute one DSL action line; return the parsed action."""
        action = parse_action(line)
        self.execute(action)
        return action

    def execute(self, action: dict[str, Any]) -> None:
        verb = action["verb"]
        if verb == "click":
            x, y = global_pt(self.driver.display(), action["nx"], action["ny"])
            self.driver.pointer_click(x, y, 1)
        elif verb == "dblclick":
            x, y = global_pt(self.driver.display(), action["nx"], action["ny"])
            self.driver.pointer_click(x, y, 2)
        elif verb == "move":
            x, y = global_pt(self.driver.display(), action["nx"], action["ny"])
            self.driver.pointer_move(x, y)
        elif verb == "scroll":
            self.driver.scroll(action["direction"], action["count"])
        elif verb == "type":
            # Newlines inside a type line become Enter key presses so multi-line
            # content (poems, notes) gets real line breaks in the target app.
            text = action["text"].replace("\r\n", "\n").replace("\r", "\n")
            segments = text.split("\n")
            for index, segment in enumerate(segments):
                if segment:
                    self.driver.type_text(segment)
                if index < len(segments) - 1:
                    self.driver.key("enter")
        elif verb == "open":
            self.driver.open_app(action["name"])
        elif verb == "key":
            self.driver.key(action["combo"])
        elif verb == "wait":
            self.driver.wait(action["ms"])
        elif verb == "done":
            return  # nothing to execute; the loop is finished
        else:  # pragma: no cover - parse_action rejects unknown verbs already
            raise ExecutorError(f"unsupported action verb: {verb!r}")


# ---------------------------------------------------------------------------
# macOS CoreGraphics backend (ctypes)


class QuartzDriver:
    """Posts CoreGraphics input events (macOS only, stdlib ctypes)."""

    kCGHIDEventTap = 0
    kCGEventLeftMouseDown = 1
    kCGEventLeftMouseUp = 2
    kCGEventMouseMoved = 5
    kCGMouseButtonLeft = 0
    kCGMouseEventClickState = 1
    kCGScrollEventUnitLine = 1

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise ExecutorError("--execute is only implemented on macOS (CoreGraphics)")
        self._cg, self._cf = self._load_frameworks()
        self._bind()
        self._require_access()

    @staticmethod
    def _load_frameworks():
        import ctypes

        for path in (
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices",
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics",
        ):
            try:
                cg = ctypes.CDLL(path)
                cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
                return cg, cf
            except OSError:
                continue
        raise ExecutorError("could not load the macOS CoreGraphics framework")

    def _bind(self) -> None:
        import ctypes

        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        class CGSize(ctypes.Structure):
            _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]

        class CGRect(ctypes.Structure):
            _fields_ = [("origin", CGPoint), ("size", CGSize)]

        self._CGPoint = CGPoint
        self._CGRect = CGRect
        cg = self._cg
        cg.CGMainDisplayID.restype = ctypes.c_uint32
        cg.CGMainDisplayID.argtypes = []
        cg.CGDisplayBounds.restype = CGRect
        cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        cg.CGDisplayPixelsWide.restype = ctypes.c_size_t
        cg.CGDisplayPixelsWide.argtypes = [ctypes.c_uint32]
        cg.CGDisplayPixelsHigh.restype = ctypes.c_size_t
        cg.CGDisplayPixelsHigh.argtypes = [ctypes.c_uint32]
        cg.CGPreflightPostEventAccess.restype = ctypes.c_bool
        cg.CGPreflightPostEventAccess.argtypes = []
        cg.CGRequestPostEventAccess.restype = ctypes.c_bool
        cg.CGRequestPostEventAccess.argtypes = []
        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, CGPoint, ctypes.c_uint32,
        ]
        cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        cg.CGEventCreateKeyboardEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool,
        ]
        cg.CGEventCreateScrollWheelEvent2.restype = ctypes.c_void_p
        cg.CGEventCreateScrollWheelEvent2.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_int32, ctypes.c_int32, ctypes.c_int32,
        ]
        cg.CGEventKeyboardSetUnicodeString.restype = None
        cg.CGEventKeyboardSetUnicodeString.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_uint16),
        ]
        cg.CGEventSetFlags.restype = None
        cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        cg.CGEventSetIntegerValueField.restype = None
        cg.CGEventSetIntegerValueField.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64,
        ]
        cg.CGEventPost.restype = None
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        self._cf.CFRelease.restype = None
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]
        self._ctypes = ctypes

    def _require_access(self) -> None:
        if self._cg.CGPreflightPostEventAccess():
            return
        # Triggers the system prompt on macOS 10.15+; the user must grant
        # Accessibility (and possibly Input Monitoring) to the terminal app.
        try:
            self._cg.CGRequestPostEventAccess()
        except Exception:
            pass
        raise ExecutorError(
            "macOS Accessibility permission is required to post input events; "
            "enable it for your terminal/app in System Settings > Privacy & Security > "
            "Accessibility (and Input Monitoring), then run --execute again"
        )

    def display(self) -> Display:
        main = self._cg.CGMainDisplayID()
        bounds = self._cg.CGDisplayBounds(main)
        width_pt = float(bounds.size.width)
        height_pt = float(bounds.size.height)
        if width_pt <= 0 or height_pt <= 0:
            raise ExecutorError("could not read the main display bounds")
        px_w = self._cg.CGDisplayPixelsWide(main)
        scale = (px_w / width_pt) if px_w > 0 else 1.0
        return Display(
            id="main",
            bounds_pt=(
                float(bounds.origin.x),
                float(bounds.origin.y),
                width_pt,
                height_pt,
            ),
            scale=scale,
        )

    def _post(self, event: Any) -> None:
        if not event:
            raise ExecutorError("CoreGraphics returned no event")
        try:
            self._cg.CGEventPost(self.kCGHIDEventTap, event)
        finally:
            self._cf.CFRelease(event)

    def _mouse_event(self, event_type: int, x: float, y: float) -> Any:
        point = self._CGPoint(float(x), float(y))
        return self._cg.CGEventCreateMouseEvent(None, event_type, point, self.kCGMouseButtonLeft)

    def pointer_move(self, x: float, y: float) -> None:
        self._post(self._mouse_event(self.kCGEventMouseMoved, x, y))

    def pointer_click(self, x: float, y: float, clicks: int) -> None:
        self.pointer_move(x, y)
        time.sleep(0.01)
        for index in range(1, clicks + 1):
            down = self._mouse_event(self.kCGEventLeftMouseDown, x, y)
            up = self._mouse_event(self.kCGEventLeftMouseUp, x, y)
            if clicks > 1:
                self._cg.CGEventSetIntegerValueField(
                    down, self.kCGMouseEventClickState, index
                )
                self._cg.CGEventSetIntegerValueField(
                    up, self.kCGMouseEventClickState, index
                )
            self._post(down)
            self._post(up)
            if index < clicks:
                time.sleep(0.05)

    def scroll(self, direction: str, count: int) -> None:
        # CoreGraphics line units: wheel1 positive = up, wheel2 positive = left.
        vertical = {"up": count, "down": -count}.get(direction, 0)
        horizontal = {"left": count, "right": -count}.get(direction, 0)
        event = self._cg.CGEventCreateScrollWheelEvent2(
            None,
            self.kCGScrollEventUnitLine,
            2 if horizontal else 1,
            vertical,
            horizontal,
            0,
        )
        self._post(event)

    def type_text(self, text: str) -> None:
        # CGEventKeyboardSetUnicodeString measures UTF-16 code units; keep
        # chunks small (20 units) to stay well inside the documented limit.
        units: list[int] = []
        for ch in text:
            encoded = ch.encode("utf-16-le")
            for i in range(0, len(encoded), 2):
                units.append(int.from_bytes(encoded[i : i + 2], "little"))
        if not units:
            return
        chunk_size = 20
        for start in range(0, len(units), chunk_size):
            chunk = units[start : start + chunk_size]
            buffer = (self._ctypes.c_uint16 * len(chunk))(*chunk)
            for key_down in (True, False):
                event = self._cg.CGEventCreateKeyboardEvent(None, 0, key_down)
                if not event:
                    raise ExecutorError("CoreGraphics returned no key event")
                self._cg.CGEventKeyboardSetUnicodeString(event, len(chunk), buffer)
                self._post(event)

    def key(self, combo: str) -> KeySpec:
        spec = parse_key_combo(combo)
        for key_down in (True, False):
            event = self._cg.CGEventCreateKeyboardEvent(None, spec.keycode, key_down)
            if not event:
                raise ExecutorError("CoreGraphics returned no key event")
            self._cg.CGEventSetFlags(event, spec.flags)
            self._post(event)
        return spec

    def open_app(self, name: str) -> None:
        # macOS ``open -a NAME`` launches the app or activates it if running.
        try:
            proc = subprocess.run(
                ["open", "-a", name],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ExecutorError(f"could not open application {name!r}: {exc}") from exc
        if proc.returncode != 0:
            detail = proc.stderr.strip() or "open -a failed"
            raise ExecutorError(f"could not open application {name!r}: {detail}")

    def wait(self, ms: int) -> None:
        time.sleep(ms / 1000.0)


def make_driver() -> InputDriver:
    """Create the platform input driver, or raise ExecutorError if unsupported."""
    if sys.platform != "darwin":
        raise ExecutorError(
            "--execute needs a macOS input backend (CoreGraphics); "
            f"this client is running on {sys.platform!r}"
        )
    return QuartzDriver()
