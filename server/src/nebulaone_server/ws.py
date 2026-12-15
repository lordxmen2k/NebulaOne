"""RFC 6455 WebSocket transport (stdlib asyncio) for the NebulaOne protocol.

WebSocket messages are text frames; each frame carries one JSON protocol
message (the same schema as the NDJSON TCP transport). Supports what the
server and reference client need: handshake, masked client frames, 16/64-bit
lengths, fragmented messages on receive, ping/pong, close handshakes and a
payload size limit.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import struct
from typing import AsyncIterator

from .engine import ScriptedActor
from .protocol import MAX_LINE_BYTES, ProtocolError, decode_message, encode_message
from .session import DEFAULT_MAX_STEPS, NebulaSession, build_manifest
from .virtual_desktop import Task, build_tasks

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_HEADER_BYTES = 16 * 1024
MAX_PAYLOAD_BYTES = MAX_LINE_BYTES + 1024

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


class WebSocketError(Exception):
    def __init__(self, message: str, code: int = 1002) -> None:
        super().__init__(message)
        self.code = code


class HandshakeError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def accept_key(key: str) -> str:
    digest = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_frame(opcode: int, payload: bytes, *, fin: bool = True, mask: bool = False) -> bytes:
    first = (0x80 if fin else 0x00) | (opcode & 0x0F)
    length = len(payload)
    header = bytearray([first])
    mask_bit = 0x80 if mask else 0x00
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header += struct.pack("!H", length)
    else:
        header.append(mask_bit | 127)
        header += struct.pack("!Q", length)
    if not mask:
        return bytes(header) + payload
    key = os.urandom(4)
    header += key
    return bytes(header) + bytes(b ^ key[i & 3] for i, b in enumerate(payload))


def _parse_client_handshake(raw: bytes) -> str:
    try:
        text = raw.decode("latin-1")
    except UnicodeDecodeError as exc:
        raise HandshakeError(400, "request is not decodable") from exc
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/"):
        raise HandshakeError(400, "bad request line")
    method, _target, version = parts
    if method != "GET":
        raise HandshakeError(400, "WebSocket handshake requires GET")
    try:
        major, _, minor = version[len("HTTP/"):].partition(".")
        if int(major) != 1 or int(minor or "0") < 1:
            raise HandshakeError(400, "HTTP/1.1 or newer required")
    except ValueError as exc:
        raise HandshakeError(400, "bad HTTP version") from exc
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            raise HandshakeError(400, "malformed header line")
        name, value = line.split(":", 1)
        headers[name.strip().lower()] = value.strip()
    upgrade_tokens = [t.strip().lower() for t in headers.get("upgrade", "").split(",")]
    if "websocket" not in upgrade_tokens:
        raise HandshakeError(400, "missing Upgrade: websocket header")
    connection_tokens = [t.strip().lower() for t in headers.get("connection", "").split(",")]
    if "upgrade" not in connection_tokens:
        raise HandshakeError(400, "missing Connection: Upgrade header")
    if headers.get("sec-websocket-version", "") != "13":
        raise HandshakeError(426, "unsupported WebSocket version; expected 13")
    key = headers.get("sec-websocket-key", "")
    try:
        decoded = base64.b64decode(key, validate=True)
    except Exception as exc:
        raise HandshakeError(400, "invalid Sec-WebSocket-Key") from exc
    if len(decoded) != 16:
        raise HandshakeError(400, "invalid Sec-WebSocket-Key length")
    return key


def handshake_response(key: str) -> bytes:
    return (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key(key)}\r\n"
        "\r\n"
    ).encode("ascii")


def handshake_error_response(status: int, message: str) -> bytes:
    reason = {400: "Bad Request", 426: "Upgrade Required"}.get(status, "Error")
    body = message.encode("utf-8")
    extra = "Sec-WebSocket-Version: 13\r\n" if status == 426 else ""
    return (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        f"{extra}\r\n"
    ).encode("ascii") + body


class WebSocketConnection:
    """Framing over a pair of asyncio streams."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        is_client: bool = False,
        max_payload: int = MAX_PAYLOAD_BYTES,
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.is_client = is_client
        self.max_payload = max_payload
        self._write_lock = asyncio.Lock()
        self._close_sent = False

    async def _write_frame(self, opcode: int, payload: bytes, *, fin: bool = True) -> None:
        frame = encode_frame(opcode, payload, fin=fin, mask=self.is_client)
        async with self._write_lock:
            if self.writer.is_closing():
                return
            self.writer.write(frame)
            await self.writer.drain()

    async def _send_data_frame(self, opcode: int, payload: bytes) -> None:
        if self._close_sent:
            raise WebSocketError("connection is closing", 1000)
        await self._write_frame(opcode, payload)

    async def send_text(self, text: str) -> None:
        await self._send_data_frame(OP_TEXT, text.encode("utf-8"))

    async def ping(self, payload: bytes = b"") -> None:
        if len(payload) > 125:
            raise ValueError("ping payload must be <= 125 bytes")
        await self._send_data_frame(OP_PING, payload)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if not self._close_sent:
            self._close_sent = True
            try:
                await self._write_frame(OP_CLOSE, struct.pack("!H", code) + reason.encode("utf-8")[:123])
            except Exception:
                pass
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass

    async def _fail(self, code: int, reason: str) -> None:
        await self.close(code, reason)

    async def _read_frame(self) -> tuple[bool, int, bytes]:
        head = await self.reader.readexactly(2)
        b1, b2 = head[0], head[1]
        fin = bool(b1 & 0x80)
        if b1 & 0x70:
            raise WebSocketError("non-zero RSV bits", 1002)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await self.reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await self.reader.readexactly(8))[0]
            if length >> 63:
                raise WebSocketError("invalid 64-bit payload length", 1002)
        if opcode >= 0x8:
            if not fin:
                raise WebSocketError("control frames must not be fragmented", 1002)
            if length > 125:
                raise WebSocketError("control frame payload too large", 1002)
        if opcode not in (OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG):
            raise WebSocketError(f"reserved opcode {opcode}", 1002)
        if length > self.max_payload:
            raise WebSocketError("message too large", 1009)
        if self.is_client and masked:
            raise WebSocketError("server frames must not be masked", 1002)
        if not self.is_client and not masked:
            raise WebSocketError("client frames must be masked", 1002)
        mask_key = await self.reader.readexactly(4) if masked else None
        payload = await self.reader.readexactly(length) if length else b""
        if mask_key is not None:
            payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        return fin, opcode, payload

    async def _on_close(self, payload: bytes) -> None:
        if len(payload) == 1:
            await self._fail(1002, "invalid close payload")
            return
        code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1000
        if not self._close_sent:
            self._close_sent = True
            try:
                await self._write_frame(OP_CLOSE, struct.pack("!H", code))
            except Exception:
                pass
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass

    async def messages(self) -> AsyncIterator[str]:
        fragments = bytearray()
        in_fragments = False
        while True:
            try:
                fin, opcode, payload = await self._read_frame()
            except (asyncio.IncompleteReadError, ConnectionError):
                return
            except WebSocketError as exc:
                await self._fail(exc.code, str(exc))
                return
            if opcode == OP_CLOSE:
                await self._on_close(payload)
                return
            if opcode == OP_PING:
                try:
                    await self._send_data_frame(OP_PONG, payload)
                except Exception:
                    return
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_BINARY:
                await self._fail(1003, "binary messages are not supported")
                return
            if opcode == OP_TEXT:
                if in_fragments:
                    await self._fail(1002, "interleaved data frame inside fragmented message")
                    return
                if fin:
                    text = self._decode_text(payload)
                    if text is None:
                        await self._fail(1007, "invalid UTF-8 in text frame")
                        return
                    yield text
                else:
                    fragments = bytearray(payload)
                    if len(fragments) > self.max_payload:
                        await self._fail(1009, "message too large")
                        return
                    in_fragments = True
                continue
            if opcode == OP_CONT:
                if not in_fragments:
                    await self._fail(1002, "unexpected continuation frame")
                    return
                fragments += payload
                if len(fragments) > self.max_payload:
                    await self._fail(1009, "message too large")
                    return
                if fin:
                    in_fragments = False
                    text = self._decode_text(bytes(fragments))
                    fragments = bytearray()
                    if text is None:
                        await self._fail(1007, "invalid UTF-8 in fragmented text")
                        return
                    yield text
                continue

    @staticmethod
    def _decode_text(payload: bytes) -> str | None:
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError:
            return None


async def ws_connect(host: str, port: int, *, path: str = "/", timeout: float | None = None) -> WebSocketConnection:
    """Open a WebSocket client connection (used by the reference client and tests)."""

    async def _open():
        reader, writer = await asyncio.open_connection(host, port)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        writer.write(request)
        await writer.drain()
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except Exception as exc:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            raise WebSocketError(f"WebSocket handshake failed: {exc}") from exc
        lines = head.decode("latin-1").split("\r\n")
        status = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        if len(status) < 2 or status[1] != "101" or headers.get("sec-websocket-accept") != accept_key(key):
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            raise WebSocketError(f"WebSocket handshake rejected: {lines[0]}")
        return WebSocketConnection(reader, writer, is_client=True)

    try:
        return await asyncio.wait_for(_open(), timeout)
    except asyncio.TimeoutError as exc:
        raise WebSocketError("WebSocket handshake timed out") from exc


class WebSocketServer:
    """WebSocket server speaking the NebulaOne v1 protocol (one JSON message per text frame)."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        tasks: list[Task] | None = None,
        actor=None,
        *,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_payload: int = MAX_PAYLOAD_BYTES,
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
        self.max_payload = max_payload
        self.observation_timeout = float(observation_timeout)
        self.log = log
        self._server: asyncio.AbstractServer | None = None
        self._sessions: set[NebulaSession] = set()
        self._connections: set[WebSocketConnection] = set()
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
        for conn in list(self._connections):
            await conn.close()
        self._connections.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            return
        try:
            key = _parse_client_handshake(head)
        except HandshakeError as exc:
            try:
                writer.write(handshake_error_response(exc.status, str(exc)))
                await writer.drain()
            except Exception:
                pass
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            return
        try:
            writer.write(handshake_response(key))
            await writer.drain()
        except Exception:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            return

        conn = WebSocketConnection(reader, writer, is_client=False, max_payload=self.max_payload)
        self._connections.add(conn)
        peer = writer.get_extra_info("peername")
        session = NebulaSession(
            self.actor,
            self.tasks,
            max_steps=self.max_steps,
            log=self.log,
            observation_timeout=self.observation_timeout,
        )
        self._sessions.add(session)
        self._log(f"client connected from {peer} session={session.session_id} (ws)")

        async def send(msg: dict) -> None:
            data = encode_message(msg, direction="s2c")
            await conn.send_text(data[:-1].decode("utf-8"))

        await session.start(send)
        try:
            async for text in conn.messages():
                try:
                    msg = decode_message(text, direction="c2s")
                except ProtocolError as exc:
                    await send({"type": "error", "code": "bad_message", "message": str(exc)})
                    await conn.close(1008, "bad message")
                    break
                if not await session.receive(msg):
                    await conn.close(1000, "bye")
                    break
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self._sessions.discard(session)
            self._connections.discard(conn)
            self._log(f"client disconnected session={session.session_id} (ws)")
            await session.close()
            await conn.close()
