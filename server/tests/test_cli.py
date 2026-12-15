import asyncio
import contextlib
import io
import json
import os
import socket
import time
import unittest
from unittest import mock

from nebulaone_server.cli import EXIT_MODEL, EXIT_OK, build_parser, main
from nebulaone_server.ollama import DEFAULT_L1_MODEL, DEFAULT_OLLAMA_URL

try:
    from test_ollama import StubOllama
except ImportError:  # pragma: no cover - when run as server.tests.test_cli
    from server.tests.test_ollama import StubOllama


def _closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class CliParserTests(unittest.TestCase):
    def test_bench_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NEBULAONE_OLLAMA_URL", None)
            os.environ.pop("NEBULAONE_L1_MODEL", None)
            args = build_parser().parse_args(["bench"])
        self.assertEqual(args.actor, "scripted")
        self.assertEqual(args.ollama_url, DEFAULT_OLLAMA_URL)
        self.assertEqual(args.model, DEFAULT_L1_MODEL)
        self.assertFalse(args.json)
        self.assertIsNone(args.out)

    def test_actor_options_honor_environment(self):
        env = {"NEBULAONE_OLLAMA_URL": "http://127.0.0.1:11500", "NEBULAONE_L1_MODEL": "custom-l1"}
        with mock.patch.dict(os.environ, env, clear=False):
            bench = build_parser().parse_args(["bench"])
            serve = build_parser().parse_args(["serve"])
        self.assertEqual(bench.ollama_url, "http://127.0.0.1:11500")
        self.assertEqual(bench.model, "custom-l1")
        self.assertEqual(serve.ollama_url, "http://127.0.0.1:11500")
        self.assertEqual(serve.model, "custom-l1")

    def test_serve_defaults(self):
        args = build_parser().parse_args(["serve"])
        self.assertEqual(args.actor, "llm")
        self.assertEqual(args.transport, "ws")
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 8765)
        self.assertIsNone(args.ws_port)
        self.assertEqual(args.max_steps, 20)

    def test_explicit_flags_override(self):
        args = build_parser().parse_args(
            [
                "serve",
                "--actor",
                "scripted",
                "--transport",
                "both",
                "--host",
                "127.0.0.1",
                "--port",
                "9000",
                "--ws-port",
                "9001",
                "--max-steps",
                "7",
            ]
        )
        self.assertEqual(args.actor, "scripted")
        self.assertEqual(args.transport, "both")
        self.assertEqual(args.port, 9000)
        self.assertEqual(args.ws_port, 9001)
        self.assertEqual(args.max_steps, 7)


class CliRunTests(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        started = time.perf_counter()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue(), time.perf_counter() - started

    def test_bench_scripted_json_ok(self):
        code, out, err, _ = self.run_main(["bench", "--json"])
        self.assertEqual(code, EXIT_OK, err)
        report = json.loads(out)
        self.assertTrue(report["all_passed"])
        self.assertEqual(report["model"], "scripted-v0")
        self.assertEqual(len(report["tasks"]), 5)
        self.assertEqual(report["step"]["n"], 16)

    def test_bench_llm_dead_endpoint_fails_fast(self):
        port = _closed_port()
        code, out, err, elapsed = self.run_main(
            ["bench", "--actor", "llm", "--ollama-url", f"http://127.0.0.1:{port}", "--model", "m"]
        )
        self.assertEqual(code, EXIT_MODEL)
        self.assertIn("could not reach Ollama", err)
        self.assertEqual(out, "")
        self.assertLess(elapsed, 15.0)

    def test_serve_llm_dead_endpoint_exits_model_error(self):
        port = _closed_port()
        code, out, err, _ = self.run_main(
            ["serve", "--actor", "llm", "--ollama-url", f"http://127.0.0.1:{port}", "--model", "m"]
        )
        self.assertEqual(code, EXIT_MODEL)
        self.assertIn("could not reach Ollama", err)

class CliBenchWithStubModelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stub = StubOllama()
        self.stub.model_names = ["fake-l1:latest"]
        self.stub.chat_chunks = ["done"]
        self.port = await self.stub.start()

    async def asyncTearDown(self):
        await self.stub.close()

    async def test_serve_llm_missing_model_exits_model_error(self):
        self.stub.model_names = ["other:7b"]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = await asyncio.to_thread(
                main,
                [
                    "serve",
                    "--actor",
                    "llm",
                    "--ollama-url",
                    f"http://127.0.0.1:{self.port}",
                    "--model",
                    "missing-l1",
                ],
            )
        self.assertEqual(code, EXIT_MODEL)
        self.assertIn("missing-l1", err.getvalue())
        self.assertIn("ollama pull", err.getvalue())

    async def test_bench_llm_uses_ollama_actor(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = await asyncio.to_thread(
                main,
                [
                    "bench",
                    "--actor",
                    "llm",
                    "--ollama-url",
                    f"http://127.0.0.1:{self.port}",
                    "--model",
                    "fake-l1",
                    "--json",
                ],
            )
        self.assertEqual(code, 1, err)  # the stub replies "done" immediately -> tasks unverified
        report = json.loads(out.getvalue())
        self.assertEqual(report["model"], "fake-l1")
        self.assertIn("ollama", report["runtime"])
        self.assertEqual(len(report["tasks"]), 5)
        self.assertTrue(all(t["steps"] == 1 and t["done"] for t in report["tasks"]))
        self.assertTrue(all(not t["success"] for t in report["tasks"]))
        chat_requests = [r for r in self.stub.requests if r["path"] == "/api/chat"]
        # 1 warm-up request at startup + 1 request per task (the stub replies "done" immediately)
        self.assertEqual(len(chat_requests), 6)
        self.assertIs(chat_requests[0]["body"]["stream"], False)
        self.assertIn("warmed up", err.getvalue())


if __name__ == "__main__":
    unittest.main()
