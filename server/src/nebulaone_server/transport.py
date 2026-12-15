"""Async TCP server speaking the NebulaOne v1 NDJSON protocol.

Loopback-oriented M0 transport kept for tests and local tooling; the product
transport is the WebSocket server in ws.py. Both share NebulaSession.
"""

from __future__ import annotations

import asyncio

from .engine import ScriptedActor
from .protocol import NDJSONDecoder, ProtocolError, encode_message
from .session import DEFAULT_MAX_STEPS, NebulaSession, build_manifest
from .virtual_desktop import Task, build_tasks


class NebulaServer:
    """TCP NDJSON protocol server; each connection gets its own NebulaSession."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        tasks: list[Task] | None = None,
        actor=None,
        *,
        max_steps: int = DEFAULT_MAX_STEPS,
        log=None,
        observation_timeout: float = 10.0,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if observation_timeout <= 0:
            raise ValueError("observation_timeout must be > 0")
        self.host = host
        self.port = port
        self.tasks = list(tasks) if tasks is not None else build_tasks()
        self.actor = actor if actor is not None else ScriptedActor(self.tasks)
        self.max_steps = max_steps
        self.observation_timeout = float(observation_timeout)
        self.log = log
        self._server: asyncio.AbstractServer | None = None
        self._sessions: set[NebulaSession] = set()
        self.bound_port: int | None = None

    def _log(self, message: str) -> None:
        if self.log is None:
            return
        try:
            self.log(message)
        except Exception:
            pass

    def manifest(self) -> dict:
        return build_manifest(self.actor)

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        sock = self._server.sockets[0]
        self.bound_port = sock.getsockname()[1]
        return self.bound_port

    async def close(self) -> None:
        for session in list(self._sessions):
            await session.close()
        self._sessions.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        decoder = NDJSONDecoder(direction="c2s")
        peer = writer.get_extra_info("peername")
        session = NebulaSession(
            self.actor,
            self.tasks,
            max_steps=self.max_steps,
            log=self.log,
            observation_timeout=self.observation_timeout,
        )
        self._sessions.add(session)
        self._log(f"client connected from {peer} session={session.session_id} (tcp)")
        write_lock = asyncio.Lock()

        async def send(msg: dict) -> None:
            data = encode_message(msg, direction="s2c")
            async with write_lock:
                if writer.is_closing():
                    return
                writer.write(data)
                await writer.drain()

        await session.start(send)
        try:
            keep_open = True
            while keep_open:
                data = await reader.read(65536)
                if not data:
                    break
                try:
                    messages = decoder.feed(data)
                except ProtocolError as exc:
                    await send({"type": "error", "code": "bad_message", "message": str(exc)})
                    break
                for msg in messages:
                    if not await session.receive(msg):
                        keep_open = False
                        break
        except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError):
            pass
        finally:
            self._sessions.discard(session)
            self._log(f"client disconnected session={session.session_id} (tcp)")
            await session.close()
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
