"""Deterministic virtual desktop for M0 benches and tests (no real screen required).

Coordinates: actions use normalized integers 0..1000 per axis, inclusive
endpoints mapping to pixel indices 0..(width-1) and 0..(height-1).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

DESKTOP_WIDTH = 1440
DESKTOP_HEIGHT = 900


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.x + self.w and self.y <= py < self.y + self.h

    def norm_center(self, width: int = DESKTOP_WIDTH, height: int = DESKTOP_HEIGHT) -> tuple[int, int]:
        cx, cy = self.center
        nx = round(cx * 1000 / (width - 1))
        ny = round(cy * 1000 / (height - 1))
        return (max(0, min(1000, nx)), max(0, min(1000, ny)))


@dataclass(frozen=True)
class Button:
    id: str
    rect: Rect
    label: str


@dataclass
class Window:
    id: str
    title: str
    rect: Rect
    buttons: dict[str, Button] = field(default_factory=dict)
    text_area: Rect | None = None
    items: list[tuple[str, Rect]] = field(default_factory=list)


ICONS: dict[str, Rect] = {
    "Notes": Rect(40, 40, 84, 84),
    "Settings": Rect(40, 148, 84, 84),
    "Files": Rect(40, 256, 84, 84),
}

ICON_TO_WINDOW = {"Notes": "notes", "Settings": "settings", "Files": "files"}

APP_ALIASES = {
    "notes": "notes",
    "settings": "settings",
    "system settings": "settings",
    "files": "files",
    "finder": "files",
}

WINDOWS: dict[str, Window] = {
    "notes": Window(
        id="notes",
        title="Notes",
        rect=Rect(200, 100, 700, 500),
        buttons={"save": Button("save", Rect(770, 112, 110, 36), "Save")},
        text_area=Rect(220, 170, 660, 400),
    ),
    "settings": Window(
        id="settings",
        title="Settings",
        rect=Rect(260, 120, 620, 440),
        buttons={"toggle_dark": Button("toggle_dark", Rect(280, 180, 160, 40), "Dark Mode")},
    ),
    "files": Window(
        id="files",
        title="Files",
        rect=Rect(240, 140, 640, 460),
        items=[
            ("report.txt", Rect(260, 220, 600, 44)),
            ("budget.csv", Rect(260, 268, 600, 44)),
        ],
    ),
}


class VirtualDesktop:
    """A small simulated desktop with icons, windows, buttons, and a text editor."""

    def __init__(self, width: int = DESKTOP_WIDTH, height: int = DESKTOP_HEIGHT) -> None:
        if width < 2 or height < 2:
            raise ValueError("desktop dimensions must be at least 2x2")
        self.width = width
        self.height = height
        self.open_windows: list[str] = []
        self.focused: str | None = None
        self.text_focus = False
        self.notes_text = ""
        self.notes_saved = False
        self.dark_mode = False
        self.selected_file: str | None = None
        self.cursor: tuple[int, int] = (0, 0)
        self.last_key: str | None = None
        self.log: list[dict] = []

    # -- coordinate mapping -------------------------------------------------
    def norm_to_px(self, nx: int, ny: int) -> tuple[int, int]:
        if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
            raise ValueError(f"normalized coordinates must be 0..1000, got ({nx}, {ny})")
        px = round(nx * (self.width - 1) / 1000)
        py = round(ny * (self.height - 1) / 1000)
        return (int(px), int(py))

    # -- window helpers -----------------------------------------------------
    def _open(self, wid: str) -> None:
        if wid in self.open_windows:
            self.open_windows.remove(wid)
        self.open_windows.append(wid)
        self.focused = wid
        self.text_focus = False

    def _top_window_at(self, px: int, py: int) -> str | None:
        for wid in reversed(self.open_windows):
            if WINDOWS[wid].rect.contains(px, py):
                return wid
        return None

    # -- actions ------------------------------------------------------------
    def apply(self, action: dict) -> dict:
        """Apply a parsed action and return its log entry."""
        verb = action.get("verb")
        if verb in ("click", "dblclick"):
            px, py = self.norm_to_px(action["nx"], action["ny"])
            self.cursor = (px, py)
            event = self._click(px, py, double=(verb == "dblclick"))
        elif verb == "move":
            px, py = self.norm_to_px(action["nx"], action["ny"])
            self.cursor = (px, py)
            event = "move"
        elif verb == "scroll":
            event = f"scroll:{action['direction']}:{action['count']}"
        elif verb == "type":
            if self.focused == "notes" and self.text_focus:
                self.notes_text += action["text"]
                event = "typed"
            else:
                event = "typed-ignored"
        elif verb == "open":
            key = " ".join(str(action.get("name", "")).lower().split())
            wid = APP_ALIASES.get(key)
            if wid is not None:
                self._open(wid)
                event = f"open:{wid}"
            else:
                event = f"open-unknown:{key}"
        elif verb == "key":
            combo = action["combo"]
            if combo == "ctrl+s" and self.focused == "notes":
                self.notes_saved = True
                event = "notes-saved"
            elif combo == "enter" and self.focused == "notes" and self.text_focus:
                self.notes_text += "\n"
                event = "newline"
            else:
                event = f"key:{combo}"
            self.last_key = combo
        elif verb == "wait":
            event = "wait"
        elif verb == "done":
            event = "done"
        else:
            raise ValueError(f"unsupported action verb: {verb!r}")
        entry = {"action": action, "event": event}
        self.log.append(entry)
        return entry

    def _click(self, px: int, py: int, double: bool = False) -> str:
        wid = self._top_window_at(px, py)
        if wid is not None:
            win = WINDOWS[wid]
            if self.focused != wid:
                self.open_windows.remove(wid)
                self.open_windows.append(wid)
                self.focused = wid
                self.text_focus = False
            for bid, button in win.buttons.items():
                if button.rect.contains(px, py):
                    if bid == "save":
                        self.notes_saved = True
                        return "clicked:save"
                    if bid == "toggle_dark":
                        self.dark_mode = not self.dark_mode
                        return "clicked:toggle_dark"
                    return f"clicked:{bid}"
            for label, rect in win.items:
                if rect.contains(px, py):
                    if wid == "files":
                        self.selected_file = label
                    return f"selected:{label}"
            if win.text_area is not None and win.text_area.contains(px, py):
                self.text_focus = True
                return "focus:text_area"
            self.text_focus = False
            return f"focus:{wid}"
        for name, rect in ICONS.items():
            if rect.contains(px, py):
                self._open(ICON_TO_WINDOW[name])
                return f"open:{ICON_TO_WINDOW[name]}"
        self.focused = None
        self.text_focus = False
        return "click:desktop"

    # -- observation --------------------------------------------------------
    def snapshot(self) -> dict:
        """Observation of the desktop, including a small accessibility-like element list."""
        a11y: list[dict] = []
        for name, rect in ICONS.items():
            nx, ny = rect.norm_center(self.width, self.height)
            a11y.append({"role": "icon", "name": name, "norm": [nx, ny]})
        for wid in self.open_windows:
            win = WINDOWS[wid]
            a11y.append({"role": "window", "name": win.title, "window": wid})
            for button in win.buttons.values():
                nx, ny = button.rect.norm_center(self.width, self.height)
                a11y.append(
                    {"role": "button", "name": button.label, "window": wid, "norm": [nx, ny]}
                )
            if win.text_area is not None:
                nx, ny = win.text_area.norm_center(self.width, self.height)
                a11y.append(
                    {"role": "text_area", "name": "editor", "window": wid, "norm": [nx, ny]}
                )
            for label, rect in win.items:
                nx, ny = rect.norm_center(self.width, self.height)
                a11y.append(
                    {"role": "list_item", "name": label, "window": wid, "norm": [nx, ny]}
                )
        return {
            "width": self.width,
            "height": self.height,
            "open_windows": list(self.open_windows),
            "focused": self.focused,
            "text_focus": self.text_focus,
            "dark_mode": self.dark_mode,
            "notes_text": self.notes_text,
            "notes_saved": self.notes_saved,
            "selected_file": self.selected_file,
            "cursor": list(self.cursor),
            "a11y": a11y,
        }


@dataclass(frozen=True)
class Task:
    id: str
    goal: str
    script: tuple[str, ...]
    verify: Callable[[VirtualDesktop], bool]


def _click_line(rect: Rect) -> str:
    nx, ny = rect.norm_center()
    return f"click {nx} {ny}"


def build_tasks() -> list[Task]:
    """Scripted M0 tasks: goal, deterministic action script, verification predicate."""
    notes_icon = _click_line(ICONS["Notes"])
    notes_text_area = _click_line(WINDOWS["notes"].text_area)
    notes_save = _click_line(WINDOWS["notes"].buttons["save"].rect)
    settings_icon = _click_line(ICONS["Settings"])
    dark_toggle = _click_line(WINDOWS["settings"].buttons["toggle_dark"].rect)
    files_icon = _click_line(ICONS["Files"])
    report_item = _click_line(WINDOWS["files"].items[0][1])
    return [
        Task(
            id="notes_hello",
            goal="Open Notes, type 'Hello, Nebula' and save.",
            script=(
                notes_icon,
                notes_text_area,
                "type " + json.dumps("Hello, Nebula"),
                notes_save,
            ),
            verify=lambda d: d.notes_text == "Hello, Nebula" and d.notes_saved,
        ),
        Task(
            id="toggle_dark",
            goal="Open Settings and turn on dark mode.",
            script=(settings_icon, dark_toggle),
            verify=lambda d: d.dark_mode is True,
        ),
        Task(
            id="files_select",
            goal="Open Files and select report.txt.",
            script=(files_icon, report_item),
            verify=lambda d: d.selected_file == "report.txt",
        ),
        Task(
            id="notes_and_dark",
            goal="Open Notes, type 'Report ready', then open Settings and turn on dark mode.",
            script=(
                notes_icon,
                notes_text_area,
                "type " + json.dumps("Report ready"),
                settings_icon,
                dark_toggle,
            ),
            verify=lambda d: d.notes_text == "Report ready" and d.dark_mode is True,
        ),
        Task(
            id="dark_mode_roundtrip",
            goal="Open Settings, turn on dark mode, then turn it off again.",
            script=(settings_icon, dark_toggle, dark_toggle),
            verify=lambda d: d.dark_mode is False
            and sum(1 for entry in d.log if entry["event"] == "clicked:toggle_dark") == 2,
        ),
    ]
