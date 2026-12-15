"""NebulaOne reference client (test-only CLI speaking protocol v1 over WS or TCP).

Drives the server's virtual desktop through the real protocol so server,
protocol, and safety work can be tested on Windows without a Mac and without
touching a real screen. Not shipped as a product client. Measures the arrival
time of each streamed action line (per-step latency).
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import sys
import time

from nebulaone_server.bench import percentile
from nebulaone_server.protocol import (
    NDJSONDecoder,
    PROTOCOL_VERSION,
    decode_message,
    encode_message,
)
from nebulaone_server.virtual_desktop import build_tasks
from nebulaone_server.ws import WebSocketError, ws_connect


def hello_message(client_id: str = "refclient") -> dict:
    return {
        "type": "hello",
        "proto_ver": PROTOCOL_VERSION,
        "client_id": client_id,
        "platform": "windows-ref",
        "displays": [
            {
                "id": "main",
                "bounds_pt": [0, 0, 1440, 900],
                "scale": 1.0,
                "bounds_px": [0, 0, 1440, 900],
            }
        ],
        "capabilities": {
            "screen": True,
            "mic": True,
            "speaker": True,
            "input": True,
            "overlay": True,
            "a11y": True,
        },
    }


class _ConnectionClosed(Exception):
    pass


class _TcpConn:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self.decoder = NDJSONDecoder(direction="s2c")
        self.queue: collections.deque = collections.deque()

    async def send(self, msg: dict) -> None:
        self.writer.write(encode_message(msg, direction="c2s"))
        await self.writer.drain()

    async def recv(self, timeout: float) -> dict:
        while not self.queue:
            data = await asyncio.wait_for(self.reader.read(65536), timeout)
            if not data:
                raise _ConnectionClosed()
            self.queue.extend(self.decoder.feed(data))
        return self.queue.popleft()

    async def close(self) -> None:
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass


class _WsConn:
    def __init__(self, ws) -> None:
        self.ws = ws
        self._iterator = ws.messages().__aiter__()

    async def send(self, msg: dict) -> None:
        data = encode_message(msg, direction="c2s")
        await self.ws.send_text(data[:-1].decode("utf-8"))

    async def recv(self, timeout: float) -> dict:
        try:
            text = await asyncio.wait_for(self._iterator.__anext__(), timeout)
        except StopAsyncIteration as exc:
            raise _ConnectionClosed() from exc
        return decode_message(text, direction="s2c")

    async def close(self) -> None:
        await self.ws.close()


async def _connect(host: str, port: int, transport: str, timeout: float):
    if transport == "tcp":
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        return _TcpConn(reader, writer)
    if transport == "ws":
        return _WsConn(await ws_connect(host, port, timeout=timeout))
    raise ValueError(f"unknown transport {transport!r}")


def _latency(step_ms: list[float]) -> dict:
    if not step_ms:
        return {"p50": 0.0, "p95": 0.0, "n": 0}
    return {
        "p50": round(percentile(step_ms, 50), 3),
        "p95": round(percentile(step_ms, 95), 3),
        "n": len(step_ms),
    }


async def run(
    host: str, port: int, goal: str, timeout: float = 10.0, transport: str = "tcp"
) -> dict:
    """Connect, greet, send one text goal, and collect messages until a terminal status."""
    result: dict = {
        "transport": transport,
        "welcome": None,
        "actions": [],
        "statuses": [],
        "error": None,
        "final_status": None,
        "ok": False,
        "step_ms": [],
        "latency": _latency([]),
    }
    step_ms: list[float] = result["step_ms"]

    try:
        conn = await _connect(host, port, transport, timeout)
    except (OSError, WebSocketError, asyncio.TimeoutError) as exc:
        result["error"] = {
            "type": "error",
            "code": "connection_failed",
            "message": f"could not connect to {host}:{port} over {transport}: {exc}",
        }
        return result

    try:
        await conn.send(hello_message())
        while True:
            msg = await conn.recv(timeout)
            if msg["type"] == "welcome":
                result["welcome"] = msg
                break
            if msg["type"] == "error":
                result["error"] = msg
                return result

        await conn.send({"type": "text", "ts": round(time.time(), 3), "text": goal})
        last = time.perf_counter()
        while True:
            msg = await conn.recv(timeout)
            now = time.perf_counter()
            mtype = msg["type"]
            if mtype == "action":
                result["actions"].append(msg)
                step_ms.append(round((now - last) * 1000.0, 3))
                last = now
            elif mtype == "status":
                result["statuses"].append(msg)
                if msg["state"] in ("idle", "stopped", "paused"):
                    result["final_status"] = msg
                    break
            elif mtype == "error":
                result["error"] = msg
                break

        final = result["final_status"]
        result["ok"] = bool(
            result["error"] is None
            and final is not None
            and final["state"] == "idle"
            and final.get("usage", {}).get("verified") is True
        )
        return result
    except _ConnectionClosed:
        if result["error"] is None:
            result["error"] = {
                "type": "error",
                "code": "connection_closed",
                "message": "server closed the connection",
            }
        return result
    except asyncio.TimeoutError:
        if result["error"] is None:
            result["error"] = {
                "type": "error",
                "code": "timeout",
                "message": f"no response within {timeout}s",
            }
        return result
    finally:
        result["latency"] = _latency(step_ms)
        try:
            await conn.close()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nebulaone-refclient",
        description="NebulaOne reference client (test-only CLI; WebSocket by default).",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--transport", choices=("ws", "tcp"), default="ws", help="wire transport (default: ws)"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--task", help="scripted task id (e.g. notes_hello)")
    group.add_argument("--goal", help="goal text sent as a 'text' message")
    parser.add_argument("--json", action="store_true", help="print the raw result as JSON")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)

    goal = args.goal
    if args.task:
        tasks = {task.id: task.goal for task in build_tasks()}
        if args.task not in tasks:
            print(
                f"unknown task id: {args.task!r}; known: {', '.join(sorted(tasks))}",
                file=sys.stderr,
            )
            return 2
        goal = tasks[args.task]

    result = asyncio.run(
        run(args.host, args.port, goal, timeout=args.timeout, transport=args.transport)
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        welcome = result.get("welcome")
        if welcome:
            print(
                f"WELCOME session={welcome['session_id']} "
                f"actor={welcome['server_manifest']['actor']['model']}"
            )
        for action in result["actions"]:
            print(f"ACTION {action['seq']}: {action['line']}")
        for status in result["statuses"]:
            print(f"STATUS state={status['state']} usage={status.get('usage', {})}")
        if result.get("error"):
            print(f"ERROR {result['error']['code']}: {result['error']['message']}")
        latency = result["latency"]
        print(f"LATENCY p50={latency['p50']}ms p95={latency['p95']}ms steps={latency['n']}")
        print(f"RESULT ok={result['ok']} steps={len(result['actions'])}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
