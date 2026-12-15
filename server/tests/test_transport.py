import asyncio
import collections
import json
import unittest

from nebulaone_server.actor import OllamaActor
from nebulaone_server.ollama import OllamaError
from nebulaone_server.protocol import NDJSONDecoder, PROTOCOL_VERSION, encode_message
from nebulaone_server.transport import NebulaServer
from nebulaone_server.virtual_desktop import build_tasks
from nebulaone_refclient.cli import hello_message

NOTES_TASK = next(t for t in build_tasks() if t.id == "notes_hello")


class FakeModelClient:
    """In-memory OllamaClient stand-in for session tests."""

    base_url = "http://stub:11434"
    model = "fake-l1"

    def __init__(self, responses):
        self.responses = list(responses)

    def chat_stream(self, messages, *, options=None, stop=None):
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        chunks = [item] if isinstance(item, str) else list(item)
        for chunk in chunks:
            yield chunk


class ClientConn:
    """Minimal test-side protocol client with a message queue."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self.decoder = NDJSONDecoder(direction="s2c")
        self.queue: collections.deque = collections.deque()

    async def send(self, msg: dict) -> None:
        self.writer.write(encode_message(msg, direction="c2s"))
        await self.writer.drain()

    async def send_raw(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def recv(self, timeout: float = 2.0) -> dict:
        while not self.queue:
            data = await asyncio.wait_for(self.reader.read(65536), timeout)
            if not data:
                raise ConnectionError("connection closed")
            self.queue.extend(self.decoder.feed(data))
        return self.queue.popleft()

    async def recv_until(self, predicate, timeout: float = 2.0, max_messages: int = 100) -> list[dict]:
        received: list[dict] = []
        for _ in range(max_messages):
            msg = await self.recv(timeout)
            received.append(msg)
            if predicate(msg):
                return received
        raise AssertionError(f"condition not met within {max_messages} messages")

    async def expect_closed(self, timeout: float = 2.0) -> bool:
        if self.queue:
            raise AssertionError(f"unexpected buffered messages: {list(self.queue)!r}")
        data = await asyncio.wait_for(self.reader.read(65536), timeout)
        return data == b""

    async def close(self) -> None:
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass


class TransportTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = NebulaServer(port=0)
        self.port = await self.server.start()
        self._conns: list[ClientConn] = []

    async def asyncTearDown(self):
        for conn in self._conns:
            await conn.close()
        await self.server.close()

    async def connect(self) -> ClientConn:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        conn = ClientConn(reader, writer)
        self._conns.append(conn)
        return conn

    async def connect_greeted(self) -> ClientConn:
        conn = await self.connect()
        await conn.send(hello_message())
        welcome = await conn.recv()
        self.assertEqual(welcome["type"], "welcome")
        return conn


class HandshakeTests(TransportTestBase):
    async def test_hello_returns_welcome_manifest(self):
        conn = await self.connect()
        await conn.send(hello_message())
        welcome = await conn.recv()
        self.assertEqual(welcome["type"], "welcome")
        self.assertEqual(welcome["proto_ver"], PROTOCOL_VERSION)
        self.assertTrue(welcome["session_id"])
        manifest = welcome["server_manifest"]
        self.assertEqual(manifest["actor"]["model"], "scripted-v0")
        self.assertEqual(manifest["actor"]["tier"], "A")
        self.assertEqual(manifest["roles"]["actor"], "local")
        self.assertIn("limits", manifest)

    async def test_two_clients_get_distinct_sessions(self):
        one = await self.connect()
        two = await self.connect()
        await one.send(hello_message())
        await two.send(hello_message())
        w1 = await one.recv()
        w2 = await two.recv()
        self.assertNotEqual(w1["session_id"], w2["session_id"])
        await one.send({"type": "ping", "ts": 1})
        self.assertEqual((await one.recv())["type"], "pong")
        await two.send({"type": "ping", "ts": 2})
        self.assertEqual((await two.recv())["type"], "pong")

    async def test_first_message_must_be_hello(self):
        conn = await self.connect()
        await conn.send({"type": "text", "ts": 1.0, "text": "hi"})
        msg = await conn.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "expected_hello")
        self.assertTrue(await conn.expect_closed())

    async def test_wrong_protocol_version_rejected(self):
        conn = await self.connect()
        hello = hello_message()
        hello["proto_ver"] = 999
        await conn.send(hello)
        msg = await conn.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "unsupported_protocol_version")
        self.assertIn(str(PROTOCOL_VERSION), msg["message"])
        self.assertTrue(await conn.expect_closed())

    async def test_invalid_hello_schema_rejected(self):
        conn = await self.connect()
        broken = json.dumps(
            {
                "type": "hello",
                "proto_ver": PROTOCOL_VERSION,
                "client_id": "c",
                "platform": "macos",
                "displays": [],
                "capabilities": {},
            }
        ).encode("utf-8") + b"\n"
        await conn.send_raw(broken)
        msg = await conn.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "bad_message")
        self.assertTrue(await conn.expect_closed())

    async def test_bad_json_returns_error_and_closes(self):
        conn = await self.connect()
        await conn.send_raw(b"{not json}\n")
        msg = await conn.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "bad_message")
        self.assertTrue(await conn.expect_closed())

    async def test_second_hello_is_rejected_but_connection_stays_open(self):
        conn = await self.connect_greeted()
        await conn.send(hello_message())
        msg = await conn.recv()
        self.assertEqual(msg["code"], "already_greeted")
        await conn.send({"type": "ping"})
        self.assertEqual((await conn.recv())["type"], "pong")


class TaskFlowTests(TransportTestBase):
    async def _collect_task(self, conn: ClientConn) -> list[dict]:
        await conn.send({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal})
        return await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] in ("idle", "stopped", "paused")
        )

    async def test_scripted_task_streams_actions_then_idle_verified(self):
        conn = await self.connect_greeted()
        messages = await self._collect_task(conn)
        self.assertEqual(messages[0]["type"], "status")
        self.assertEqual(messages[0]["state"], "acting")
        actions = [m for m in messages if m["type"] == "action"]
        self.assertEqual([a["seq"] for a in actions], [1, 2, 3, 4])
        self.assertEqual([a["line"] for a in actions], list(NOTES_TASK.script))
        final = messages[-1]
        self.assertEqual(final["type"], "status")
        self.assertEqual(final["state"], "idle")
        self.assertEqual(final["usage"], {"task": "notes_hello", "steps": 4, "verified": True})

    async def test_task_resolves_by_id_too(self):
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": "toggle_dark"})
        messages = await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] == "idle"
        )
        actions = [m for m in messages if m["type"] == "action"]
        self.assertEqual(len(actions), 2)
        self.assertEqual(messages[-1]["usage"]["verified"], True)

    async def test_unknown_goal_returns_error(self):
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": "make me a sandwich"})
        msg = await conn.recv()
        self.assertEqual(msg["type"], "error")
        self.assertEqual(msg["code"], "unknown_goal")
        # connection still usable
        await conn.send({"type": "ping", "ts": 5})
        self.assertEqual((await conn.recv())["ts"], 5)

    async def test_ping_pong_variants(self):
        conn = await self.connect_greeted()
        await conn.send({"type": "ping", "ts": 123.5})
        msg = await conn.recv()
        self.assertEqual(msg, {"type": "pong", "ts": 123.5})
        await conn.send({"type": "ping"})
        msg = await conn.recv()
        self.assertEqual(msg, {"type": "pong"})

    async def test_ignored_client_messages_produce_no_error(self):
        conn = await self.connect_greeted()
        await conn.send(
            {"type": "frame", "ts": 1.0, "display_id": "main", "keyframe": True, "image_b64": "aGk="}
        )
        await conn.send({"type": "audio_ul", "ts": 1.1, "pcm_b64": "AA==", "sample_rate": 16000})
        await conn.send({"type": "confirm_response", "request_id": "r1", "allow": True})
        await conn.send({"type": "ping", "ts": 7})
        msg = await conn.recv()
        self.assertEqual(msg, {"type": "pong", "ts": 7})

    async def test_busy_when_task_already_running(self):
        conn = await self.connect_greeted()
        payload = encode_message({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal}, "c2s")
        await conn.send_raw(payload + payload)
        messages = await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] == "idle"
        )
        codes = [m.get("code") for m in messages if m["type"] == "error"]
        self.assertIn("busy", codes)

    async def test_stop_cancels_running_task(self):
        conn = await self.connect_greeted()
        text = encode_message({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal}, "c2s")
        stop = encode_message({"type": "stop"}, "c2s")
        await conn.send_raw(text + stop)
        messages = await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] in ("stopped", "idle", "paused")
        )
        final = messages[-1]
        self.assertEqual(final["type"], "status")
        self.assertEqual(final["state"], "stopped")
        self.assertFalse(any(m.get("state") == "idle" for m in messages if m["type"] == "status"))
        # session remains usable after stop
        await conn.send({"type": "ping", "ts": 42})
        self.assertEqual((await conn.recv())["ts"], 42)

    async def test_user_takeover_pauses_running_task(self):
        conn = await self.connect_greeted()
        text = encode_message({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal}, "c2s")
        takeover = encode_message({"type": "user_takeover", "ts": 1.05}, "c2s")
        await conn.send_raw(text + takeover)
        messages = await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] in ("paused", "idle", "stopped")
        )
        self.assertEqual(messages[-1]["state"], "paused")

    async def test_stop_without_active_task_reports_stopped(self):
        conn = await self.connect_greeted()
        await conn.send({"type": "stop"})
        msg = await conn.recv()
        self.assertEqual(msg["type"], "status")
        self.assertEqual(msg["state"], "stopped")


class ModelActorTransportTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self, responses):
        return FakeModelClient(responses)

    async def asyncSetUp(self):
        self.server = None
        self._conns: list[ClientConn] = []

    async def asyncTearDown(self):
        for conn in self._conns:
            await conn.close()
        if self.server is not None:
            await self.server.close()

    async def start_server(self, client, *, max_steps=20) -> None:
        tasks = build_tasks()
        actor = OllamaActor(client, tasks=tasks)
        self.server = NebulaServer(port=0, tasks=tasks, actor=actor, max_steps=max_steps)
        self.port = await self.server.start()

    async def connect_greeted(self, expected_model: str = "fake-l1"):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        conn = ClientConn(reader, writer)
        self._conns.append(conn)
        await conn.send(hello_message())
        welcome = await conn.recv()
        self.assertEqual(welcome["type"], "welcome")
        self.assertEqual(welcome["server_manifest"]["actor"]["model"], expected_model)
        self.assertIn("ollama", welcome["server_manifest"]["actor"]["runtime"])
        return conn

    async def test_model_actor_streams_actions_done_and_verified_usage(self):
        client = self.make_client(
            ["click 57 91\n", "click 382 412\n", ['type "Hello, Nebula"'], ["click 573 145"], ["done"]]
        )
        await self.start_server(client)
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal})
        messages = await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] == "idle"
        )
        actions = [m for m in messages if m["type"] == "action"]
        self.assertEqual([a["seq"] for a in actions], [1, 2, 3, 4, 5])
        self.assertEqual(actions[-1]["line"], "done")
        self.assertEqual(
            messages[-1]["usage"], {"task": "notes_hello", "steps": 5, "verified": True}
        )

    async def test_model_actor_accepts_free_goal_without_task_verification(self):
        client = self.make_client(["click 500 500\n", "done\n"])
        await self.start_server(client)
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": "make me a sandwich"})
        messages = await conn.recv_until(
            lambda m: m["type"] == "status" and m["state"] == "idle"
        )
        self.assertFalse(any(m.get("code") == "unknown_goal" for m in messages if m["type"] == "error"))
        self.assertEqual(messages[-1]["usage"], {"task": None, "steps": 2, "verified": None})

    async def test_model_endpoint_failure_reports_model_error(self):
        client = self.make_client([OllamaError("could not reach Ollama at http://stub:11434")])
        await self.start_server(client)
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal})
        msgs = await conn.recv_until(lambda m: m["type"] == "error")
        self.assertEqual(msgs[-1]["code"], "model_error")
        self.assertIn("could not reach Ollama", msgs[-1]["message"])
        # connection stays usable after an error
        await conn.send({"type": "ping", "ts": 9})
        self.assertEqual((await conn.recv())["ts"], 9)

    async def test_invalid_model_output_reports_actor_error(self):
        client = self.make_client(["nonsense", "still nonsense"])
        await self.start_server(client)
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": NOTES_TASK.goal})
        msgs = await conn.recv_until(lambda m: m["type"] == "error")
        self.assertEqual(msgs[-1]["code"], "actor_error")
        self.assertIn("no valid action line", msgs[-1]["message"])

    async def test_step_limit_reports_error(self):
        client = self.make_client(["click 57 211\n", "click 250 222\n"])
        await self.start_server(client, max_steps=2)
        conn = await self.connect_greeted()
        await conn.send({"type": "text", "ts": 1.0, "text": "toggle_dark"})
        msgs = await conn.recv_until(lambda m: m["type"] == "error")
        self.assertEqual(msgs[-1]["code"], "step_limit")
        actions = [m for m in msgs if m["type"] == "action"]
        self.assertEqual(len(actions), 2)


if __name__ == "__main__":
    unittest.main()
