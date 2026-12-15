"""Transport-agnostic NebulaOne protocol session (shared by TCP and WebSocket servers).

A session owns the handshake state, one virtual desktop, and at most one running
goal. The transport supplies a `send` coroutine and feeds decoded client messages
into `receive`; `receive` returns False when the connection must close.
"""

from __future__ import annotations

import asyncio
import time
import uuid

from .dsl import ActionSyntaxError, parse_action
from .engine import ActorError, ScriptedActor, UnknownGoalError, first_line
from .ollama import OllamaError
from .protocol import PROTOCOL_VERSION, ProtocolError
from .virtual_desktop import Task, VirtualDesktop, build_tasks

DEFAULT_MAX_STEPS = 20


def _now() -> float:
    return round(time.time(), 3)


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
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        self.tasks = list(tasks) if tasks is not None else build_tasks()
        self.actor = actor if actor is not None else ScriptedActor(self.tasks)
        self.max_steps = max_steps
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.desktop = VirtualDesktop()
        self.greeted = False
        self._send = None
        self._active: asyncio.Task | None = None
        self._cancel_state = "paused"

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
                await self._emit(
                    {
                        "type": "error",
                        "code": "expected_hello",
                        "message": f"first message must be 'hello', got {mtype!r}",
                    }
                )
                return False
            if msg["proto_ver"] != PROTOCOL_VERSION:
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
                await self._emit(
                    {
                        "type": "error",
                        "code": "busy",
                        "message": "a task is already running; wait for idle or send stop",
                    }
                )
                return True
            self._cancel_state = "paused"
            self._active = asyncio.create_task(self._run_goal(msg["text"]))
        elif mtype == "user_takeover":
            await self._cancel_active("paused")
        elif mtype == "stop":
            await self._cancel_active("stopped")
        elif mtype in ("confirm_response", "frame", "audio_ul"):
            # M2: no pending confirmations and no client frames consumed yet; accepted and ignored.
            return True
        else:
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

    async def _run_goal(self, goal: str) -> None:
        try:
            episode = self.actor.begin(goal)
        except UnknownGoalError as exc:
            await self._emit({"type": "error", "code": "unknown_goal", "message": str(exc)})
            return
        task = self.actor.known_task(goal)
        await self._emit({"type": "status", "state": "acting", "model": self.actor.model})
        seq = 0
        hit_limit = True
        try:
            for _ in range(self.max_steps):
                await asyncio.sleep(0)
                snapshot = self.desktop.snapshot()
                iterator = episode.next_action(snapshot)
                line = await asyncio.to_thread(first_line, iterator)
                if line is None:
                    hit_limit = False
                    break
                seq += 1
                action = parse_action(line)
                self.desktop.apply(action)
                await self._emit({"type": "action", "line": line, "seq": seq, "ts": _now()})
                if action["verb"] == "done":
                    hit_limit = False
                    break
            if hit_limit:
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
            await self._emit({"type": "error", "code": "model_error", "message": str(exc)})
            return
        except ActorError as exc:
            await self._emit({"type": "error", "code": "actor_error", "message": str(exc)})
            return
        except ActionSyntaxError as exc:
            await self._emit({"type": "error", "code": "execution_failed", "message": str(exc)})
            return
        verified = bool(task.verify(self.desktop)) if task is not None else None
        await self._emit(
            {
                "type": "status",
                "state": "idle",
                "model": self.actor.model,
                "usage": {
                    "task": task.id if task is not None else None,
                    "steps": seq,
                    "verified": verified,
                },
            }
        )
