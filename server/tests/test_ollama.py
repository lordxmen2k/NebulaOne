import asyncio
import json
import socket
import unittest

from nebulaone_server.ollama import OllamaClient, OllamaError


class StubOllama:
    """Minimal HTTP/1.1 server that speaks the Ollama endpoints used by OllamaClient."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.version_text = "0.32.4"
        self.model_names: list[str] = ["fake-l1:latest"]
        self.chat_mode = "ok"  # ok | http404 | stream_error | http500
        self.chat_chunks: list[str] = ["click ", "57 91"]
        self._server: asyncio.AbstractServer | None = None
        self.port: int | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("utf-8").split("\r\n")
            method, path, _ = lines[0].split(" ")
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            length = int(headers.get("content-length", "0"))
            body = await reader.readexactly(length) if length else b""
            payload = json.loads(body.decode("utf-8")) if body else None
            self.requests.append({"method": method, "path": path, "body": payload})
            await self._route(path, payload, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _route(self, path: str, payload, writer: asyncio.StreamWriter) -> None:
        if path == "/api/version":
            await self._send_json(writer, 200, {"version": self.version_text})
            return
        if path == "/api/tags":
            await self._send_json(writer, 200, {"models": [{"name": n} for n in self.model_names]})
            return
        if path == "/api/chat":
            if self.chat_mode == "http404":
                await self._send_json(writer, 404, {"error": "model 'fake-l1' not found, try pulling it first"})
                return
            if self.chat_mode == "http500":
                await self._send_json(writer, 500, {"error": "internal boom"})
                return
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/x-ndjson\r\n"
                b"Transfer-Encoding: chunked\r\n"
                b"Connection: close\r\n\r\n"
            )
            await writer.drain()
            if self.chat_mode == "stream_error":
                await self._write_chunk(writer, json.dumps({"message": {"content": "click"}, "done": False}) + "\n")
                await self._write_chunk(writer, json.dumps({"error": "runner exploded"}) + "\n")
            else:
                for piece in self.chat_chunks:
                    line = json.dumps({"message": {"content": piece}, "done": False}) + "\n"
                    await self._write_chunk(writer, line)
                await self._write_chunk(writer, json.dumps({"message": {"content": ""}, "done": True}) + "\n")
            writer.write(b"0\r\n\r\n")
            await writer.drain()
            return
        await self._send_json(writer, 404, {"error": f"unknown path {path}"})

    async def _write_chunk(self, writer: asyncio.StreamWriter, text: str) -> None:
        data = text.encode("utf-8")
        writer.write(f"{len(data):x}\r\n".encode("ascii") + data + b"\r\n")
        await writer.drain()

    async def _send_json(self, writer: asyncio.StreamWriter, status: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        reason = {200: "OK", 404: "Not Found", 500: "Internal Server Error"}[status]
        writer.write(
            f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
            + body
        )
        await writer.drain()


def _closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class OllamaClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stub = StubOllama()
        self.port = await self.stub.start()
        self.base_url = f"http://127.0.0.1:{self.port}"

    async def asyncTearDown(self):
        await self.stub.close()

    def client(self, **kwargs) -> OllamaClient:
        return OllamaClient(self.base_url, kwargs.pop("model", "fake-l1"), **kwargs)

    async def test_chat_stream_yields_content_chunks_and_sends_options(self):
        self.stub.chat_chunks = ["click ", "57", " 91"]
        client = self.client()
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        chunks = await asyncio.to_thread(
            lambda: list(
                client.chat_stream(
                    messages, options={"temperature": 0.0, "num_predict": 32}, stop=["\n"]
                )
            )
        )
        self.assertEqual(chunks, ["click ", "57", " 91"])
        self.assertEqual(len(self.stub.requests), 1)
        req = self.stub.requests[0]
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["path"], "/api/chat")
        body = req["body"]
        self.assertEqual(body["model"], "fake-l1")
        self.assertEqual(body["messages"], messages)
        self.assertIs(body["stream"], True)
        self.assertEqual(body["options"]["temperature"], 0.0)
        self.assertEqual(body["options"]["num_predict"], 32)
        self.assertEqual(body["options"]["stop"], ["\n"])

    async def test_chat_stream_omits_stop_when_not_given(self):
        client = self.client()
        await asyncio.to_thread(lambda: list(client.chat_stream([{"role": "user", "content": "u"}])))
        body = self.stub.requests[0]["body"]
        self.assertNotIn("stop", body["options"])

    async def test_chat_stream_http_404_raises_actionable_error_without_retry(self):
        self.stub.chat_mode = "http404"
        client = self.client()
        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(lambda: list(client.chat_stream([{"role": "user", "content": "u"}])))
        text = str(ctx.exception)
        self.assertIn("fake-l1", text)
        self.assertIn("404", text)
        self.assertIn("not found", text.lower())
        self.assertEqual(len(self.stub.requests), 1, "must fail fast, never retry")

    async def test_chat_stream_http_500_raises(self):
        self.stub.chat_mode = "http500"
        client = self.client()
        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(lambda: list(client.chat_stream([{"role": "user", "content": "u"}])))
        self.assertIn("500", str(ctx.exception))
        self.assertIn("internal boom", str(ctx.exception))

    async def test_chat_stream_error_object_raises(self):
        self.stub.chat_mode = "stream_error"
        client = self.client()
        seen: list[str] = []

        def consume():
            for chunk in client.chat_stream([{"role": "user", "content": "u"}]):
                seen.append(chunk)

        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(consume)
        self.assertIn("runner exploded", str(ctx.exception))
        self.assertEqual(seen, ["click"])

    async def test_chat_stream_connection_refused_fails_fast(self):
        port = _closed_port()
        client = OllamaClient(f"http://127.0.0.1:{port}", "fake-l1", timeout=3.0)
        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(lambda: list(client.chat_stream([{"role": "user", "content": "u"}])))
        self.assertIn(str(port), str(ctx.exception))

    async def test_version_and_tags(self):
        self.stub.model_names = ["fake-l1:latest", "other:7b"]
        client = self.client()
        self.assertEqual(await asyncio.to_thread(client.version), "0.32.4")
        self.assertEqual(await asyncio.to_thread(client.tags), ["fake-l1:latest", "other:7b"])

    async def test_check_accepts_latest_alias(self):
        self.stub.model_names = ["fake-l1:latest"]
        client = self.client(model="fake-l1")
        info = await asyncio.to_thread(client.check)
        self.assertEqual(info["version"], "0.32.4")
        self.assertEqual(info["model"], "fake-l1")

    async def test_check_fails_with_actionable_message_when_model_missing(self):
        self.stub.model_names = ["other:7b"]
        client = self.client(model="fake-l1")
        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(client.check)
        text = str(ctx.exception)
        self.assertIn("fake-l1", text)
        self.assertIn("ollama pull", text)

    async def test_check_fails_when_server_down(self):
        port = _closed_port()
        client = OllamaClient(f"http://127.0.0.1:{port}", "fake-l1", timeout=3.0)
        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(client.check)
        self.assertIn("Ollama", str(ctx.exception))

    async def test_warmup_posts_minimal_non_stream_chat(self):
        client = self.client()
        await asyncio.to_thread(client.warmup)
        chat_requests = [r for r in self.stub.requests if r["path"] == "/api/chat"]
        self.assertEqual(len(chat_requests), 1)
        body = chat_requests[0]["body"]
        self.assertEqual(body["model"], "fake-l1")
        self.assertIs(body["stream"], False)
        self.assertEqual(body["options"]["num_predict"], 1)
        self.assertEqual(body["messages"][0]["role"], "user")

    async def test_warmup_raises_on_http_error(self):
        self.stub.chat_mode = "http404"
        client = self.client()
        with self.assertRaises(OllamaError) as ctx:
            await asyncio.to_thread(client.warmup)
        self.assertIn("404", str(ctx.exception))
        self.assertEqual(len(self.stub.requests), 1)

    def test_rejects_unsupported_scheme(self):
        with self.assertRaises(OllamaError):
            OllamaClient("ftp://127.0.0.1:11434", "fake-l1")
        with self.assertRaises(OllamaError):
            OllamaClient("not-a-url", "fake-l1")


if __name__ == "__main__":
    unittest.main()
