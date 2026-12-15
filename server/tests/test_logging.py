import asyncio
import unittest

from nebulaone_refclient.cli import hello_message
from nebulaone_server.cli import build_parser
from nebulaone_server.protocol import decode_message, encode_message
from nebulaone_server.session import NebulaSession
from nebulaone_server.virtual_desktop import build_tasks
from nebulaone_server.ws import WebSocketServer, ws_connect

TASKS = build_tasks()
TOGGLE = next(t for t in TASKS if t.id == "toggle_dark")


class SessionLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def _start_session(self, logs):
        session = NebulaSession(tasks=TASKS, log=logs.append)
        sent = []

        async def send(msg):
            sent.append(msg)

        await session.start(send)
        await session.receive(hello_message("log-test"))
        return session, sent

    async def test_scripted_goal_logs_hello_goal_steps_and_done(self):
        logs = []
        session, sent = await self._start_session(logs)
        await session.receive({"type": "text", "ts": 0, "text": TOGGLE.goal})
        await asyncio.wait_for(session._active, 5)
        self.assertEqual(sent[0]["type"], "welcome")
        text = "\n".join(logs)
        self.assertIn(f"hello session={session.session_id}", text)
        self.assertIn("client='log-test'", text)
        self.assertIn(f"text session={session.session_id} goal=", text)
        self.assertIn(f"goal start session={session.session_id} task=toggle_dark", text)
        self.assertIn(f"step 1 observe session={session.session_id}", text)
        self.assertIn('"open_windows":[]', text)
        self.assertIn("step 1 action", text)
        self.assertIn(TOGGLE.script[0], text)
        self.assertIn(f"step 2 action session={session.session_id}: {TOGGLE.script[1]}", text)
        self.assertIn("(infer ", text)
        self.assertIn(f"goal done session={session.session_id} task=toggle_dark", text)
        self.assertIn("steps=2 verified=True", text)

    async def test_unknown_goal_logs_error(self):
        logs = []
        session, _ = await self._start_session(logs)
        await session.receive({"type": "text", "ts": 0, "text": "no such goal"})
        await asyncio.wait_for(session._active, 5)
        self.assertIn("code=unknown_goal", "\n".join(logs))

    async def test_protocol_errors_are_logged(self):
        logs = []
        session = NebulaSession(tasks=TASKS, log=logs.append)

        async def send(_msg):
            pass

        await session.start(send)
        self.assertFalse(await session.receive({"type": "text", "ts": 0, "text": "hi"}))
        self.assertIn("first message must be 'hello'", "\n".join(logs))
        self.assertFalse(
            await session.receive({"type": "hello", "proto_ver": 99, "client_id": "x"})
        )
        self.assertIn("unsupported protocol version 99", "\n".join(logs))

    async def test_cancel_logs_takeover_and_stop(self):
        logs = []
        session, _ = await self._start_session(logs)
        await session.receive({"type": "user_takeover", "ts": 0})
        await session.receive({"type": "stop", "ts": 0})
        text = "\n".join(logs)
        self.assertIn(f"cancel session={session.session_id} -> paused", text)
        self.assertIn(f"cancel session={session.session_id} -> stopped", text)

    def test_log_callback_exceptions_do_not_break_session(self):
        def bad_log(_message):
            raise RuntimeError("log sink down")

        session = NebulaSession(tasks=TASKS, log=bad_log)
        session._log("hello")  # must not raise


class CliQuietOptionTests(unittest.TestCase):
    def test_serve_logging_on_by_default_and_quiet_disables(self):
        self.assertFalse(build_parser().parse_args(["serve"]).quiet)
        self.assertTrue(build_parser().parse_args(["serve", "--quiet"]).quiet)


class ServerConnectionLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def test_ws_server_logs_connect_goal_and_disconnect(self):
        logs = []
        server = WebSocketServer(port=0, log=logs.append)
        port = await server.start()
        try:
            conn = await ws_connect("127.0.0.1", port)
            await conn.send_text(encode_message(hello_message("ws-log"), direction="c2s").decode().strip())
            messages = conn.messages()
            iterator = messages.__aiter__()
            first = decode_message(await asyncio.wait_for(iterator.__anext__(), 5), direction="s2c")
            self.assertEqual(first["type"], "welcome")
            goal = encode_message({"type": "text", "ts": 0, "text": TOGGLE.goal}, direction="c2s").decode().strip()
            await conn.send_text(goal)
            seen_idle = False
            while not seen_idle:
                msg = decode_message(await asyncio.wait_for(iterator.__anext__(), 5), direction="s2c")
                if msg["type"] == "status" and msg["state"] == "idle":
                    seen_idle = True
            await conn.close()
            for _ in range(50):
                if any("client disconnected" in line for line in logs):
                    break
                await asyncio.sleep(0.02)
        finally:
            await server.close()
        text = "\n".join(logs)
        self.assertIn("client connected from", text)
        self.assertIn("(ws)", text)
        self.assertIn("goal done", text)
        self.assertIn("verified=True", text)
        self.assertIn("client disconnected", text)


if __name__ == "__main__":
    unittest.main()
