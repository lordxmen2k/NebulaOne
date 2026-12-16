"""Recognise when a goal names a macOS application to open.

Used by the session in remote-screen mode: when the goal says "Open Notes…",
"use Notes", "in TextEdit…", the session emits an ``open "<app>"`` action before
the first model step so the client launches or activates that app and observes
it. Unknown app names are left to the model.
"""

from __future__ import annotations

import re

# Alias -> canonical macOS application name passed to the client's `open -a`.
APP_ALIASES: dict[str, str] = {
    "notes": "Notes",
    "textedit": "TextEdit",
    "text edit": "TextEdit",
    "settings": "System Settings",
    "system settings": "System Settings",
    "system preferences": "System Settings",
    "finder": "Finder",
    "files": "Finder",
    "safari": "Safari",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "firefox": "Firefox",
    "mail": "Mail",
    "calendar": "Calendar",
    "reminders": "Reminders",
    "messages": "Messages",
    "terminal": "Terminal",
    "calculator": "Calculator",
    "preview": "Preview",
    "pages": "Pages",
    "numbers": "Numbers",
    "keynote": "Keynote",
    "music": "Music",
    "photos": "Photos",
    "maps": "Maps",
    "facetime": "FaceTime",
    "app store": "App Store",
    "appstore": "App Store",
    "word": "Microsoft Word",
    "microsoft word": "Microsoft Word",
    "excel": "Microsoft Excel",
    "microsoft excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "microsoft powerpoint": "Microsoft PowerPoint",
}

_VERBS = r"(?:open|launch|start|use|using|switch\s+to|go\s+to|in|with)"
_ALIASES = "|".join(re.escape(alias) for alias in sorted(APP_ALIASES, key=len, reverse=True))
_PATTERN = re.compile(
    rf"\b{_VERBS}\s+(?:the\s+|my\s+)?({_ALIASES})(?:\s+app)?\b", re.IGNORECASE
)


def detect_app_to_open(goal: str) -> str | None:
    """Return the canonical app name the goal asks to open, or None."""
    if not isinstance(goal, str):
        return None
    match = _PATTERN.search(goal)
    if match is None:
        return None
    alias = " ".join(match.group(1).lower().split())
    return APP_ALIASES.get(alias)
