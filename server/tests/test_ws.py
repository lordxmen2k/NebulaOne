import asyncio
import json
import socket
import struct
import unittest

from nebulaone_refclient.cli import hello_message
from nebulaone_server.protocol import PROTOCOL_VERSION
from nebulaone_server.virtual_desktop import build_tasks
from nebulaone_server.ws import (
    WebSocketConnection,
    WebSocketError,
    WebSocketServer,
    accept_key,
    encode_frame,
    ws_connect,
)

TASK = next(t for t in build_tasks() if t.id == "toggle_dark")
RFC_KEY = "dGhlIHNhbXBsZSBub25jZQ=="
RFC_ACCEPT = "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def ws_request(key=RFC_KEY, version="13", extra_headers="", path="/", method="GET", http="HTTP/1.1"):
    return (
        f"{method} {path} {http}\r\n"
        f"Host: 127.0.0.1\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: keep-alive, Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: {version}\r\n"
        f"{extra_headers}\r\n"
    ).encode("ascii")


def _closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


async def raw_connect(port, key=RFC_KEY):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(ws_request(key))
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2.0)
    return reader, writer, head.decode("latin-1")


async def raw_http(port, request: bytes) -> str:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    try:
        data = await asyncio.wait_for(reader.read(), 2.0)
    except (ConnectionError, asyncio.IncompleteReadError):
        data = b""
    try:
        writer.close()
        await writer.wait_closed()
    except Exception:
        pass
    return data.decode("latin-1")


class RawWS:
    """Raw frame-level WebSocket client for protocol edge-case tests."""

    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    async def send_frame(self, opcode, payload: bytes, *, fin=True, mask=True):
        self.writer.write(encode_frame(opcode, payload, fin=fin, mask=mask))
        await self.writer.drain()

    async def send_text(self, text, *, mask=True, fin=True, opcode=0x1):
        await self.send_frame(opcode, text.encode("utf-8"), fin=fin, mask=mask)

    async def recv_frame(self, timeout=2.0):
        head = await asyncio.wait_for(self.reader.readexactly(2), timeout)
        b1, b2 = head[0], head[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        if masked:
            raise AssertionError("server frames must not be masked")
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await self.reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await self.reader.readexactly(8))[0]
        payload = await self.reader.readexactly(length) if length else b""
        return fin, opcode, payload

    async def expect_close(self, timeout=2.0) -> int:
        fin, opcode, payload = await self.recv_frame(timeout)
        if opcode != 0x8:
            raise AssertionError(f"expected close frame, got opcode {opcode} payload={payload!r}")
        if not fin:
            raise AssertionError("close frame must have FIN set")
        return struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1005

    async def expect_eof(self, timeout=2.0) -> bool:
        data = await asyncio.wait_for(self.reader.read(1024), timeout)
        return data == b""

    async def close(self):
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass


class WSClient:
    """High-level test client over WebSocketConnection."""

    def __init__(self, conn: WebSocketConnection):
        self.conn = conn
        self._iterator = conn.messages().__aiter__()

    async def send(self, msg: dict):
        await self.conn.send_text(json.dumps(msg, separators=(",", ":")))

    async def recv(self, timeout=2.0):
        try:
            text = await asyncio.wait_for(self._iterator.__anext__(), timeout)
        except StopAsyncIteration:
            return None
        return json.loads(text)

    async def recv_until(self, predicate, timeout=2.0, max_messages=100) -> list[dict]:
        received: list[dict] = []
        for _ in range(max_messages):
            msg = await self.recv(timeout)
            if msg is None:
                raise ConnectionError("connection closed")
            received.append(msg)
            if predicate(msg):
                return received
        raise AssertionError(f"condition not met within {max_messages} messages")

    async def expect_closed(self, timeout=2.0) -> bool:
        return await self.recv(timeout) is None

    async def close(self):
        await self.conn.close()


class HandshakeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = WebSocketServer(port=0)
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    def test_accept_key_matches_rfc_example(self):
        self.assertEqual(accept_key(RFC_KEY), RFC_ACCEPT)

    async def test_valid_handshake_returns_101_with_accept(self):
        reader, writer, head = await raw_connect(self.port)
        raw = RawWS(reader, writer)
        self.assertTrue(head.startswith("HTTP/1.1 101 Switching Protocols"))
        self.assertIn(f"Sec-WebSocket-Accept: {RFC_ACCEPT}", head)
        self.assertIn("Upgrade: websocket", head)
        await raw.close()

    async def test_rejects_missing_upgrade_header(self):
        request = (
            "GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {RFC_KEY}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        response = await raw_http(self.port, request)
        self.assertTrue(response.startswith("HTTP/1.1 400"), response)

    async def test_rejects_wrong_version_with_426(self):
        response = await raw_http(self.port, ws_request(version="8"))
        self.assertTrue(response.startswith("HTTP/1.1 426"), response)

    async def test_rejects_bad_key(self):
        response = await raw_http(self.port, ws_request(key="not-base64!!"))
        self.assertTrue(response.startswith("HTTP/1.1 400"), response)
        response = await raw_http(self.port, ws_request(key="YWJj"))  # too short
        self.assertTrue(response.startswith("HTTP/1.1 400"), response)

    async def test_rejects_non_get_and_http_1_0(self):
        response = await raw_http(self.port, ws_request(method="POST"))
        self.assertTrue(response.startswith("HTTP/1.1 400"), response)
        response = await raw_http(self.port, ws_request(http="HTTP/1.0"))
        self.assertTrue(response.startswith("HTTP/1.1 400"), response)


class FlowTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = WebSocketServer(port=0)
        self.port = await self.server.start()
        self._clients: list[WSClient] = []
        self._raws: list[RawWS] = []

    async def asyncTearDown(self):
        for client in self._clients:
            await client.close()
        for raw in self._raws:
            await raw.close()
        await self.server.close()

    async def connect(self) -> WSClient:
        conn = await ws_connect("127.0.0.1", self.port, timeout=3.0)
        client = WSClient(conn)
        self._clients.append(client)
        return client

    async def connect_greeted(self) -> WSClient:
        client = await self.connect()
        await client.send(hello_message())
        welcome = await client.recv()
        self.assertEqual(welcome["type"], "welcome")
        return client

    async def raw(self) -> RawWS:
        reader, writer, head = await raw_connect(self.port)
        self.assertTrue(head.startswith("HTTP/1.1 101"), head)
        raw = RawWS(reader, writer)
        self._raws.append(raw)
        return raw


class WebSocketFlowTests(FlowTestCase):
    async def test_hello_welcome_and_task_flow(self):
        client = await self.connect()
        await client.send(hello_message())
        welcome = await client.recv()
        self.assertEqual(welcome["type"], "welcome")
        self.assertEqual(welcome["proto_ver"], PROTOCOL_VERSION)
        manifest = welcome["server_manifest"]
        self.assertEqual(manifest["actor"]["model"], "scripted-v0")
        self.assertEqual(manifest["actor"]["tier"], "A")

        await client.send({"type": "text", "ts": 1.0, "text": TASK.goal})
        messages = await client.recv_until(
            lambda m: m["type"] == "status" and m["state"] == "idle", timeout=3.0
        )
        actions = [m for m in messages if m["type"] == "action"]
        self.assertEqual([a["seq"] for a in actions], [1, 2])
        self.assertEqual([a["line"] for a in actions], list(TASK.script))
        self.assertEqual(messages[-1]["usage"], {"task": "toggle_dark", "steps": 2, "verified": True})

    async def test_two_clients_get_distinct_sessions(self):
        one = await self.connect()
        two = await self.connect()
        await one.send(hello_message())
        await two.send(hello_message())
        w1 = await one.recv()
        w2 = await two.recv()
        self.assertNotEqual(w1["session_id"], w2["session_id"])
        await one.send({"type": "ping", "ts": 3})
        self.assertEqual(await one.recv(), {"type": "pong", "ts": 3})
        await two.send({"type": "ping", "ts": 4})
        self.assertEqual(await two.recv(), {"type": "pong", "ts": 4})

    async def test_first_message_must_be_hello(self):
        client = await self.connect()
        await client.send({"type": "text", "ts": 1.0, "text": "hi"})
        msg = await client.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "expected_hello")
        self.assertTrue(await client.expect_closed())

    async def test_bad_json_sends_error_and_closes(self):
        client = await self.connect_greeted()
        await client.conn.send_text("{oops")
        msg = await client.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "bad_message")
        self.assertTrue(await client.expect_closed())

    async def test_ping_frame_gets_pong_frame(self):
        raw = await self.raw()
        await raw.send_frame(0x9, b"abc")
        fin, opcode, payload = await raw.recv_frame()
        self.assertTrue(fin)
        self.assertEqual(opcode, 0xA)
        self.assertEqual(payload, b"abc")

    async def test_fragmented_text_message_is_reassembled(self):
        raw = await self.raw()
        payload = json.dumps(hello_message()).encode("utf-8")
        mid = len(payload) // 2
        await raw.send_frame(0x1, payload[:mid], fin=False)
        await raw.send_frame(0x0, payload[mid:], fin=True)
        fin, opcode, data = await raw.recv_frame()
        self.assertEqual(opcode, 0x1)
        welcome = json.loads(data.decode("utf-8"))
        self.assertEqual(welcome["type"], "welcome")

    async def test_unmasked_client_frame_closes_with_1002(self):
        raw = await self.raw()
        await raw.send_text(json.dumps(hello_message()), mask=False)
        self.assertEqual(await raw.expect_close(), 1002)

    async def test_binary_frame_closes_with_1003(self):
        raw = await self.raw()
        await raw.send_frame(0x2, b"\x00\x01")
        self.assertEqual(await raw.expect_close(), 1003)

    async def test_fragmented_control_frame_closes_with_1002(self):
        raw = await self.raw()
        await raw.send_frame(0x9, b"x", fin=False)
        self.assertEqual(await raw.expect_close(), 1002)

    async def test_unexpected_continuation_closes_with_1002(self):
        raw = await self.raw()
        await raw.send_frame(0x0, b"x", fin=True)
        self.assertEqual(await raw.expect_close(), 1002)

    async def test_oversized_message_closes_with_1009(self):
        self.server.max_payload = 512
        raw = await self.raw()
        await raw.send_text("x" * 1024)
        self.assertEqual(await raw.expect_close(), 1009)

    async def test_close_frame_is_echoed(self):
        raw = await self.raw()
        await raw.send_frame(0x8, struct.pack("!H", 1000))
        self.assertEqual(await raw.expect_close(), 1000)
        self.assertTrue(await raw.expect_eof())

    async def test_invalid_utf8_closes_with_1007(self):
        raw = await self.raw()
        await raw.send_frame(0x1, b"\xff\xfe")
        self.assertEqual(await raw.expect_close(), 1007)


class FrameCodecTests(unittest.IsolatedAsyncioTestCase):
    async def _messages_from_frames(self, frames: bytes) -> list[str]:
        reader = asyncio.StreamReader()
        reader.feed_data(frames)
        reader.feed_eof()

        class DummyWriter:
            def is_closing(self):
                return False

            def write(self, data):
                pass

            async def drain(self):
                pass

            def close(self):
                pass

            async def wait_closed(self):
                pass

        conn = WebSocketConnection(reader, DummyWriter(), is_client=False)
        return [text async for text in conn.messages()]

    async def test_16bit_and_64bit_length_frames_decode(self):
        small = "a" * 200
        large = "b" * 70000
        frames = encode_frame(0x1, small.encode(), mask=True) + encode_frame(0x1, large.encode(), mask=True)
        self.assertEqual(await self._messages_from_frames(frames), [small, large])

    async def test_wrong_mask_direction_is_rejected_by_client(self):
        reader = asyncio.StreamReader()
        reader.feed_data(encode_frame(0x1, b"{}", mask=True))  # server frames must be unmasked
        reader.feed_eof()

        class DummyWriter:
            def is_closing(self):
                return False

            def write(self, data):
                pass

            async def drain(self):
                pass

            def close(self):
                pass

            async def wait_closed(self):
                pass

        conn = WebSocketConnection(reader, DummyWriter(), is_client=True)
        self.assertEqual([t async for t in conn.messages()], [])


class ConnectFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_connect_to_closed_port_raises(self):
        port = _closed_port()
        with self.assertRaises((WebSocketError, OSError)):
            await ws_connect("127.0.0.1", port, timeout=2.0)


if __name__ == "__main__":
    unittest.main()
