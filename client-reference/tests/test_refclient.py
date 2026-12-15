import asyncio
import contextlib
import io
import json
import socket
import unittest

from nebulaone_refclient.cli import hello_message, main as refclient_main, run as refclient_run
from nebulaone_server.protocol import validate_message
from nebulaone_server.transport import NebulaServer
from nebulaone_server.virtual_desktop import build_tasks
from nebulaone_server.ws import WebSocketServer

TASKS = {task.id: task for task in build_tasks()}


def _closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class HelloTests(unittest.TestCase):
    def test_hello_message_is_valid(self):
        msg = hello_message()
        self.assertEqual(validate_message(msg, "c2s"), "hello")
        self.assertEqual(msg["platform"], "windows-ref")
        self.assertEqual(len(msg["displays"]), 1)


class RefClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = NebulaServer(port=0)
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    async def test_every_scripted_task_succeeds_end_to_end(self):
        self.assertEqual(len(TASKS), 5)
        for task_id, task in TASKS.items():
            with self.subTest(task=task_id):
                result = await refclient_run(
                    "127.0.0.1", self.port, task.goal, timeout=5.0, transport="tcp"
                )
                self.assertTrue(result["ok"], result)
                self.assertIsNone(result["error"])
                self.assertEqual(result["transport"], "tcp")
                self.assertEqual(result["welcome"]["server_manifest"]["actor"]["model"], "scripted-v0")
                self.assertEqual([a["line"] for a in result["actions"]], list(task.script))
                self.assertEqual(
                    [a["seq"] for a in result["actions"]], list(range(1, len(task.script) + 1))
                )
                final = result["final_status"]
                self.assertEqual(final["state"], "idle")
                self.assertEqual(final["usage"]["task"], task_id)
                self.assertEqual(final["usage"]["steps"], len(task.script))
                self.assertTrue(final["usage"]["verified"])
                self.assertEqual(len(result["step_ms"]), len(task.script))
                self.assertTrue(all(ms > 0 for ms in result["step_ms"]))
                self.assertEqual(result["latency"]["n"], len(task.script))
                self.assertGreater(result["latency"]["p50"], 0)
                self.assertLessEqual(result["latency"]["p50"], result["latency"]["p95"])

    async def test_unknown_goal_reports_error(self):
        result = await refclient_run(
            "127.0.0.1", self.port, "definitely not a scripted goal", timeout=5.0, transport="tcp"
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "unknown_goal")
        self.assertEqual(result["actions"], [])

    async def test_cli_returns_zero_and_prints_actions(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = await asyncio.to_thread(
                refclient_main,
                ["--port", str(self.port), "--task", "toggle_dark", "--transport", "tcp"],
            )
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("WELCOME session=", text)
        self.assertIn("actor=scripted-v0", text)
        self.assertIn("ACTION 1: click", text)
        self.assertIn("STATUS state=acting", text)
        self.assertIn("STATUS state=idle", text)
        self.assertIn("LATENCY p50=", text)
        self.assertIn("RESULT ok=True steps=2", text)

    async def test_cli_json_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = await asyncio.to_thread(
                refclient_main,
                ["--port", str(self.port), "--task", "files_select", "--json", "--transport", "tcp"],
            )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["actions"]), 2)
        self.assertEqual(payload["latency"]["n"], 2)

    def test_cli_unknown_task_id_exits_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = refclient_main(["--task", "does_not_exist", "--port", "1"])
        self.assertEqual(code, 2)
        self.assertIn("unknown task id", err.getvalue())

    async def test_cli_returns_nonzero_for_unknown_goal(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = await asyncio.to_thread(
                refclient_main,
                ["--port", str(self.port), "--goal", "no such goal", "--transport", "tcp"],
            )
        self.assertEqual(code, 1)
        self.assertIn("ERROR unknown_goal", out.getvalue())

    async def test_connection_refused_is_reported_not_raised(self):
        port = _closed_port()
        result = await refclient_run("127.0.0.1", port, "hi", timeout=2.0, transport="tcp")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "connection_failed")


class RefClientWebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = WebSocketServer(port=0)
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    async def test_every_scripted_task_succeeds_over_ws(self):
        self.assertEqual(len(TASKS), 5)
        for task_id, task in TASKS.items():
            with self.subTest(task=task_id):
                result = await refclient_run(
                    "127.0.0.1", self.port, task.goal, timeout=5.0, transport="ws"
                )
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["transport"], "ws")
                self.assertEqual([a["line"] for a in result["actions"]], list(task.script))
                self.assertEqual(
                    [a["seq"] for a in result["actions"]], list(range(1, len(task.script) + 1))
                )
                final = result["final_status"]
                self.assertEqual(final["usage"], {
                    "task": task_id, "steps": len(task.script), "verified": True
                })
                self.assertEqual(result["latency"]["n"], len(task.script))
                self.assertGreater(result["latency"]["p50"], 0)

    async def test_cli_defaults_to_websocket(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = await asyncio.to_thread(
                refclient_main, ["--port", str(self.port), "--task", "notes_hello"]
            )
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("WELCOME session=", text)
        self.assertIn("LATENCY p50=", text)
        self.assertIn("RESULT ok=True steps=4", text)

    async def test_cli_json_over_ws(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = await asyncio.to_thread(
                refclient_main,
                ["--port", str(self.port), "--task", "notes_and_dark", "--json"],
            )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["transport"], "ws")
        self.assertEqual(len(payload["actions"]), 5)
        self.assertEqual(payload["latency"]["n"], 5)

    async def test_unknown_goal_over_ws(self):
        result = await refclient_run(
            "127.0.0.1", self.port, "definitely not a scripted goal", timeout=5.0, transport="ws"
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "unknown_goal")
        self.assertEqual(result["actions"], [])

    async def test_connection_refused_over_ws(self):
        port = _closed_port()
        result = await refclient_run("127.0.0.1", port, "hi", timeout=2.0, transport="ws")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "connection_failed")


if __name__ == "__main__":
    unittest.main()
