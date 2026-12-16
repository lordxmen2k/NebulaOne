"""Transport-agnostic NebulaOne protocol session (shared by TCP and WebSocket servers).

A session owns the handshake state, one virtual desktop, and at most one running
goal. The transport supplies a `send` coroutine and feeds decoded client messages
into `receive`; `receive` returns False when the connection must close.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Callable

from .apps import detect_app_to_open
from .dsl import ActionSyntaxError, parse_action
from .engine import ActorError, ScriptedActor, UnknownGoalError, first_line
from .ollama import OllamaError
from .protocol import PROTOCOL_VERSION, ProtocolError
from .virtual_desktop import Task, VirtualDesktop, build_tasks

DEFAULT_MAX_STEPS = 20

STATE_FIELDS = (
    "open_windows",
    "focused",
    "text_focus",
    "dark_mode",
    "notes_text",
    "notes_saved",
    "selected_file",
    "cursor",
)

LogFn = Callable[[str], None]


def _now() -> float:
    return round(time.time(), 3)


def _state_summary(snapshot: dict) -> str:
    if isinstance(snapshot.get("state"), dict):
        state = snapshot["state"]
    else:
        state = {key: snapshot[key] for key in STATE_FIELDS if key in snapshot}
    return json.dumps(state, separators=(",", ":"), ensure_ascii=False, default=str)


def _obs_signature(snapshot: dict) -> str:
    """Stable signature of a client observation, used to detect no-change repeats."""
    try:
        return json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(snapshot)


def _short(text: str, limit: int = 160) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def build_manifest(actor) -> dict:
    return {
        "protocol": PROTOCOL_VERSION,
        "actor": {
            "model": actor.model,
            "tier": getattr(actor, "tier", "A"),
            "runtime": getattr(actor, "runtime", ""),
        },
        "roles": {"actor": "local", "planner": "disabled", "asr": "cpu", "tts": "cpu"},
        "limits": {"max_actions_per_sec": 10},
    }


class NebulaSession:
    """One client connection's protocol state."""

    def __init__(
        self,
        actor=None,
        tasks: list[Task] | None = None,
        *,
        max_steps: int = DEFAULT_MAX_STEPS,
        session_id: str | None = None,
        log: LogFn | None = None,
        observation_timeout: float = 10.0,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if observation_timeout <= 0:
            raise ValueError("observation_timeout must be > 0")
        self.tasks = list(tasks) if tasks is not None else build_tasks()
        self.actor = actor if actor is not None else ScriptedActor(self.tasks)
        self.max_steps = max_steps
        self.observation_timeout = float(observation_timeout)
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.log = log
        self.desktop = VirtualDesktop()
        self.greeted = False
        self._send = None
        self._active: asyncio.Task | None = None
        self._cancel_state = "paused"
        self.remote_observation: dict | None = None
        self._obs_count = 0
        self._obs_event = asyncio.Event()

    def _log(self, message: str) -> None:
        if self.log is None:
            return
        try:
            self.log(message)
        except Exception:
            pass

    def manifest(self) -> dict:
        return build_manifest(self.actor)

    async def start(self, send) -> None:
        self._send = send

    async def _emit(self, msg: dict) -> None:
        if self._send is None:
            raise RuntimeError("session.start(send) must be called first")
        await self._send(msg)

    async def receive(self, msg: dict) -> bool:
        """Handle one decoded c2s message. Returns False when the connection must close."""
        mtype = msg["type"]
        if not self.greeted:
            if mtype != "hello":
                self._log(
                    f"reject session={self.session_id}: first message must be 'hello' "
                    f"(got {mtype!r})"
                )
                await self._emit(
                    {
                        "type": "error",
                        "code": "expected_hello",
                        "message": f"first message must be 'hello', got {mtype!r}",
                    }
                )
                return False
            if msg["proto_ver"] != PROTOCOL_VERSION:
                self._log(
                    f"reject session={self.session_id}: unsupported protocol version "
                    f"{msg['proto_ver']}"
                )
                await self._emit(
                    {
                        "type": "error",
                        "code": "unsupported_protocol_version",
                        "message": (
                            f"server speaks protocol {PROTOCOL_VERSION}, "
                            f"client sent {msg['proto_ver']}"
                        ),
                    }
                )
                return False
            self.greeted = True
            displays = msg.get("displays")
            self._log(
                f"hello session={self.session_id} client={msg.get('client_id')!r} "
                f"platform={msg.get('platform')!r} displays={len(displays) if isinstance(displays, list) else 0}"
            )
            await self._emit(
                {
                    "type": "welcome",
                    "proto_ver": PROTOCOL_VERSION,
                    "session_id": self.session_id,
                    "server_manifest": self.manifest(),
                }
            )
            return True

        if mtype == "hello":
            self._log(f"error session={self.session_id} code=already_greeted")
            await self._emit(
                {"type": "error", "code": "already_greeted", "message": "session already greeted"}
            )
        elif mtype == "ping":
            pong: dict = {"type": "pong"}
            if "ts" in msg:
                pong["ts"] = msg["ts"]
            await self._emit(pong)
        elif mtype == "text":
            existing = self._active
            if existing is not None and not existing.done():
                self._log(f"busy session={self.session_id}: goal rejected while a task is running")
                await self._emit(
                    {
                        "type": "error",
                        "code": "busy",
                        "message": "a task is already running; wait for idle or send stop",
                    }
                )
                return True
            self._log(f"text session={self.session_id} goal={_short(msg['text'])!r}")
            self._cancel_state = "paused"
            self._active = asyncio.create_task(self._run_goal(msg["text"]))
        elif mtype == "user_takeover":
            await self._cancel_active("paused")
        elif mtype == "stop":
            await self._cancel_active("stopped")
        elif mtype == "frame":
            observation = msg.get("observation")
            if isinstance(observation, dict):
                self.remote_observation = observation
                self._obs_count += 1
                self._obs_event.set()
                elements = observation.get("a11y")
                if not isinstance(elements, list):
                    elements = observation.get("elements")
                count = len(elements) if isinstance(elements, list) else 0
                self._log(
                    f"frame session={self.session_id} observation elements={count} "
                    f"state={_state_summary(observation)}"
                )
            return True
        elif mtype in ("confirm_response", "audio_ul"):
            # M2: no pending confirmations and no client audio consumed yet; accepted and ignored.
            return True
        else:
            self._log(f"error session={self.session_id} code=unsupported_message type={mtype!r}")
            await self._emit(
                {
                    "type": "error",
                    "code": "unsupported_message",
                    "message": f"message type {mtype!r} is not handled by this server",
                }
            )
        return True

    async def _cancel_active(self, state: str) -> None:
        existing = self._active
        self._log(f"cancel session={self.session_id} -> {state}")
        if existing is not None and not existing.done():
            self._cancel_state = state
            existing.cancel()
            try:
                await existing
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        await self._emit({"type": "status", "state": state, "model": self.actor.model})

    async def close(self) -> None:
        existing = self._active
        if existing is not None and not existing.done():
            existing.cancel()
            try:
                await existing
            except (asyncio.CancelledError, Exception):
                pass

    async def _wait_for_observation(self, after: int) -> bool:
        """Wait until a client observation frame newer than ``after`` arrives."""
        if self._obs_count > after:
            return True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.observation_timeout
        while self._obs_count <= after:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return self._obs_count > after
            self._obs_event.clear()
            if self._obs_count > after:
                return True
            try:
                await asyncio.wait_for(self._obs_event.wait(), remaining)
            except asyncio.TimeoutError:
                return self._obs_count > after
        return True

    async def _emit_observation_timeout(self) -> None:
        self._log(
            f"error session={self.session_id} code=observation_timeout: "
            f"no observation frame within {self.observation_timeout}s"
        )
        await self._emit(
            {
                "type": "error",
                "code": "observation_timeout",
                "message": (
                    f"client sent no observation frame within "
                    f"{self.observation_timeout}s"
                ),
            }
        )

    async def _run_goal(self, goal: str) -> None:
        try:
            episode = self.actor.begin(goal)
        except UnknownGoalError as exc:
            self._log(f"error session={self.session_id} code=unknown_goal: {exc}")
            await self._emit({"type": "error", "code": "unknown_goal", "message": str(exc)})
            return
        # Remote-screen mode: if the client has sent an observation frame, the
        # actor plans against that real-screen observation and the session waits
        # for a fresh frame after every action instead of mutating the virtual
        # desktop. Without observations the virtual desktop path is unchanged.
        remote = self.remote_observation is not None
        task = None if remote else self.actor.known_task(goal)
        task_label = task.id if task is not None else ("remote-screen" if remote else "free-form")
        self._log(
            f"goal start session={self.session_id} "
            f"task={task_label} max_steps={self.max_steps}"
        )
        await self._emit({"type": "status", "state": "acting", "model": self.actor.model})
        seq = 0
        hit_limit = True
        repeated_stop = False
        prev_line: str | None = None
        prev_sig: str | None = None
        # Remote mode: if the goal names an application ("Open Notes…", "use
        # Notes", "in TextEdit…"), open it before the first model step so the
        # model plans against that app's real screen.
        opening = detect_app_to_open(goal) if remote else None
        auto_open = opening is not None and self.max_steps >= 1
        try:
            if auto_open:
                seen = self._obs_count
                open_line = f"open {json.dumps(opening, ensure_ascii=False)}"
                seq += 1
                self._log(
                    f"step {seq} action session={self.session_id}: {open_line} (auto-open from goal)"
                )
                await self._emit(
                    {"type": "action", "line": open_line, "seq": seq, "ts": _now()}
                )
                if not await self._wait_for_observation(seen):
                    await self._emit_observation_timeout()
                    return
            for _ in range(self.max_steps - (1 if auto_open else 0)):
                await asyncio.sleep(0)
                if remote:
                    snapshot = self.remote_observation
                    seen = self._obs_count
                    sig = _obs_signature(snapshot)
                else:
                    snapshot = self.desktop.snapshot()
                    seen = 0
                    sig = ""
                self._log(
                    f"step {seq + 1} observe session={self.session_id} "
                    f"state={_state_summary(snapshot)}"
                )
                iterator = episode.next_action(snapshot)
                started = time.perf_counter()
                line = await asyncio.to_thread(first_line, iterator)
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                if line is None:
                    self._log(f"step {seq + 1} session={self.session_id}: actor returned no action")
                    hit_limit = False
                    break
                if remote and line == prev_line and sig == prev_sig:
                    # Same action again on a screen that did not change: executing
                    # it again would repeat the effect (duplicate typing/clicks).
                    self._log(
                        f"step {seq + 1} session={self.session_id}: repeated action {line!r} "
                        f"with unchanged observation; stopping"
                    )
                    hit_limit = False
                    repeated_stop = True
                    break
                seq += 1
                action = parse_action(line)
                if not remote:
                    self.desktop.apply(action)
                self._log(
                    f"step {seq} action session={self.session_id}: {line} "
                    f"(infer {elapsed_ms:.1f} ms)"
                )
                await self._emit({"type": "action", "line": line, "seq": seq, "ts": _now()})
                if action["verb"] == "done":
                    hit_limit = False
                    break
                if remote:
                    prev_line = line
                    prev_sig = sig
                if remote and not await self._wait_for_observation(seen):
                    await self._emit_observation_timeout()
                    return
            if hit_limit:
                self._log(
                    f"error session={self.session_id} code=step_limit: "
                    f"actor exceeded {self.max_steps} steps"
                )
                await self._emit(
                    {
                        "type": "error",
                        "code": "step_limit",
                        "message": f"actor exceeded {self.max_steps} steps",
                    }
                )
                return
        except asyncio.CancelledError:
            return
        except OllamaError as exc:
            self._log(f"error session={self.session_id} code=model_error: {exc}")
            await self._emit({"type": "error", "code": "model_error", "message": str(exc)})
            return
        except ActorError as exc:
            self._log(f"error session={self.session_id} code=actor_error: {exc}")
            await self._emit({"type": "error", "code": "actor_error", "message": str(exc)})
            return
        except ActionSyntaxError as exc:
            self._log(f"error session={self.session_id} code=execution_failed: {exc}")
            await self._emit({"type": "error", "code": "execution_failed", "message": str(exc)})
            return
        verified = bool(task.verify(self.desktop)) if task is not None else None
        usage: dict = {
            "task": task.id if task is not None else None,
            "steps": seq,
            "verified": verified,
        }
        if repeated_stop:
            usage["stopped"] = "repeated_action"
        self._log(
            f"goal done session={self.session_id} task={task.id if task is not None else None} "
            f"steps={seq} verified={verified}"
            + (" stopped=repeated_action" if repeated_stop else "")
        )
        await self._emit(
            {
                "type": "status",
                "state": "idle",
                "model": self.actor.model,
                "usage": usage,
            }
        )
