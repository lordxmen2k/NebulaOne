"""L1 actor: turns (goal, desktop observation) into streamed NebulaOne DSL actions.

The actor keeps a multi-turn trace (system prompt, then observation -> action
turns) so the model sees the effects of its own actions in fresh observations.
Each step is one streaming Ollama request stopped at the first newline; complete
DSL lines are validated and yielded as soon as they arrive.
"""

from __future__ import annotations

import json
from typing import Iterator

from .dsl import ActionSyntaxError, parse_action
from .engine import ActorError, find_task
from .virtual_desktop import Task, build_tasks

SYSTEM_PROMPT = """You are a GUI agent on a virtual desktop. Reply with EXACTLY one line, chosen from this DSL:
click <nx> <ny>
dblclick <nx> <ny>
move <nx> <ny>
scroll up|down|left|right <count>
type "<text>"
open "<app name>"  (for example: open "Notes")
key <combo>        (for example: key enter, key ctrl+s)
wait <ms>
done

Rules:
- One single line only. No explanation, no numbering, no code fences, no quotes around the line.
- Each element below already shows its exact click line; copy that whole line to click it.
- To open or switch to an application the Goal names (for example "Open Notes", "use Notes", "open TextEdit", "in Safari", "Settings"), reply open "<app name>" first (for example: open "Notes"), even if another app is already focused or has a text field. Do not click Dock icons.
- Typing only works when text_focus is true. If text_focus is false, click the text_area element first; a type line sent while text_focus is false is ignored.
- Text MUST be wrapped in double quotes, like: type "Hello, world". Keep the whole action on one line; write line breaks inside the text as \\n.
- If the Goal quotes the exact text to type, copy that text exactly (same capitalisation, no single quotes).
- If the Goal asks you to write or compose the text (a poem, a note, a message, an email), write it yourself in the type line: keep it short (at most 3 sentences or 4 short lines) and include what the Goal says. Do not copy the Goal instructions as the text.
- Do the goal in the exact order written, one action per reply.
- If State already shows the Goal is complete, reply: done
- If your previous action already had the effect the goal needed, do not repeat it; move on to the next step or reply done."""

STATE_FIELDS = (
    "open_windows",
    "focused",
    "text_focus",
    "dark_mode",
    "notes_text",
    "notes_saved",
    "selected_file",
)

CORRECTIVE_PROMPT = (
    "Your last reply was not a valid action line. Reply with exactly one valid "
    "NebulaOne DSL action line and nothing else."
)


def build_observation(goal: str, observation: dict, first: bool) -> str:
    """Render the goal (first turn only), state and clickable elements as prompt text.

    Works for both the server's virtual-desktop snapshot (state fields at the
    top level, elements under ``a11y``) and a client-supplied real-screen
    observation (``{"state": {...}, "a11y"|"elements": [...]}``).
    """
    lines: list[str] = []
    if first:
        lines.append(f"Goal: {goal.strip()}")
    if isinstance(observation.get("state"), dict):
        state = observation["state"]
    else:
        state = {field: observation.get(field) for field in STATE_FIELDS}
    lines.append("State: " + json.dumps(state))
    lines.append("Elements:")
    elements = observation.get("a11y")
    if not isinstance(elements, list):
        elements = observation.get("elements")
    if not isinstance(elements, list):
        elements = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        role = element.get("role", "element")
        name = element.get("name", "")
        norm = element.get("norm")
        if isinstance(norm, (list, tuple)) and len(norm) == 2:
            lines.append(f'- {role} "{name}" -> click {norm[0]} {norm[1]}')
        else:
            lines.append(f'- {role} "{name}"')
    lines.append("Next action line:")
    return "\n".join(lines)


class ActionLineExtractor:
    """Accumulates streamed model text and yields complete, valid DSL lines.

    Prose, code fences and malformed lines are skipped; a line is only emitted
    after parse_action accepts it, so whatever leaves this class is valid DSL.
    """

    MAX_LINE_CHARS = 2048
    RAW_TEXT_LIMIT = 200

    def __init__(self) -> None:
        self._buf = ""
        self._discarding = False
        self._raw = ""

    @property
    def pending(self) -> int:
        return len(self._buf)

    @property
    def raw_text(self) -> str:
        return self._raw

    def feed(self, chunk: str) -> list[str]:
        if not isinstance(chunk, str):
            raise TypeError("ActionLineExtractor.feed expects str")
        self._raw = (self._raw + chunk)[: self.RAW_TEXT_LIMIT]
        self._buf += chunk
        lines: list[str] = []
        while True:
            newline = self._buf.find("\n")
            if newline == -1:
                if len(self._buf) > self.MAX_LINE_CHARS:
                    self._buf = ""
                    self._discarding = True
                break
            raw = self._buf[:newline]
            self._buf = self._buf[newline + 1 :]
            if self._discarding:
                self._discarding = False
                continue
            if len(raw) > self.MAX_LINE_CHARS:
                continue
            line = normalize_action_line(raw)
            if line is not None:
                lines.append(line)
        return lines

    def finish(self) -> list[str]:
        raw = self._buf
        self._buf = ""
        if self._discarding:
            self._discarding = False
            return []
        if not raw or len(raw) > self.MAX_LINE_CHARS:
            return []
        line = normalize_action_line(raw)
        return [line] if line is not None else []


def normalize_action_line(raw: str) -> str | None:
    """Strip common model artifacts and return the line if it is valid DSL."""
    text = raw.strip()
    if not text:
        return None
    text = text.strip("`").strip()
    if text.startswith("- "):
        text = text[2:].strip()
    prefix = "next action line:"
    if text.lower().startswith(prefix):
        text = text[len(prefix):].strip()
    text = text.strip("`").strip()
    if not text or text.startswith("```"):
        return None
    try:
        parse_action(text)
    except ActionSyntaxError:
        return None
    return text


class OllamaEpisode:
    """One goal's multi-turn trace against the L1 model."""

    def __init__(self, actor: "OllamaActor", goal: str) -> None:
        self.actor = actor
        self.goal = goal.strip()
        self.messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self._first = True

    def next_action(self, observation: dict) -> Iterator[str]:
        observation_text = build_observation(self.goal, observation, first=self._first)
        request = list(self.messages)
        request.append({"role": "user", "content": observation_text})
        last_raw = ""
        attempts = self.actor.max_retries + 1
        for _ in range(attempts):
            stream = self.actor.client.chat_stream(
                request,
                options=self.actor.request_options(),
                stop=["\n"],
            )
            extractor = ActionLineExtractor()
            found: str | None = None
            try:
                for chunk in stream:
                    for line in extractor.feed(chunk):
                        found = line
                        break
                    if found is not None:
                        break
                if found is None:
                    tail = extractor.finish()
                    if tail:
                        found = tail[0]
            finally:
                close = getattr(stream, "close", None)
                if close is not None:
                    close()
            last_raw = extractor.raw_text
            if found is not None:
                self.messages.append({"role": "user", "content": observation_text})
                self.messages.append({"role": "assistant", "content": found})
                self._first = False
                yield found
                return
            request = request + [{"role": "user", "content": CORRECTIVE_PROMPT}]
        raise ActorError(
            f"model produced no valid action line after {attempts} attempt(s); "
            f"last output: {last_raw!r}"
        )


class OllamaActor:
    """L1 actor backed by a local Ollama chat model."""

    tier = "A"

    def __init__(
        self,
        client,
        *,
        tasks: list[Task] | None = None,
        max_retries: int = 1,
        num_predict: int = 160,
        temperature: float = 0.0,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if num_predict < 1:
            raise ValueError("num_predict must be >= 1")
        self.client = client
        self.model = client.model
        self.runtime = f"ollama ({client.base_url})"
        self.tasks = list(tasks) if tasks is not None else build_tasks()
        self.max_retries = max_retries
        self.num_predict = num_predict
        self.temperature = temperature

    def known_task(self, goal: str) -> Task | None:
        return find_task(self.tasks, goal)

    def request_options(self) -> dict:
        return {"temperature": self.temperature, "num_predict": self.num_predict}

    def begin(self, goal: str) -> OllamaEpisode:
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError("goal must be a non-empty string")
        return OllamaEpisode(self, goal)
