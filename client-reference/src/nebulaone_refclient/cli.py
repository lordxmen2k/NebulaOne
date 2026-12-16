"""NebulaOne reference client (CLI speaking protocol v1 over WS or TCP).

Drives the server's virtual desktop through the real protocol so server,
protocol, and safety work can be tested without a Mac. By default it only
prints the streamed action lines (no real screen touched). With ``--execute``
on macOS it also applies each action line to the local screen through the
CoreGraphics backend in ``executor.py``. Measures the arrival time of each
streamed action line (per-step latency).
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import sys
import time

from nebulaone_refclient.executor import ActionExecutor, ExecutorError, make_driver
from nebulaone_refclient.observer import ObserverError, frontmost_matches, make_observer
from nebulaone_server.bench import percentile
from nebulaone_server.protocol import (
    NDJSONDecoder,
    PROTOCOL_VERSION,
    decode_message,
    encode_message,
)
from nebulaone_server.virtual_desktop import build_tasks
from nebulaone_server.ws import WebSocketError, ws_connect


def frame_message(observation: dict, display_id: str = "main") -> dict:
    """Client->server screen frame carrying a real-screen observation."""
    return {
        "type": "frame",
        "ts": round(time.time(), 3),
        "display_id": display_id,
        "observation": observation,
    }


def _frontmost_app(observation: object) -> str:
    if isinstance(observation, dict):
        state = observation.get("state")
        if isinstance(state, dict):
            value = state.get("frontmost_app")
            if isinstance(value, str):
                return value
    return ""


def _wait_for_app_observation(
    observer, app_name: str, timeout: float = 8.0, poll: float = 0.25
) -> dict:
    """Observe until the application opened by an ``open`` action is frontmost.

    Returns the observation that matched, or the last observation if the app
    never reported itself as frontmost before ``timeout``.
    """
    deadline = time.monotonic() + timeout
    observation = observer.observe()
    while not frontmost_matches(app_name, _frontmost_app(observation)):
        if time.monotonic() >= deadline:
            return observation
        time.sleep(poll)
        observation = observer.observe()
    return observation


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
    host: str,
    port: int,
    goal: str,
    timeout: float = 10.0,
    transport: str = "tcp",
    executor: ActionExecutor | None = None,
    observer=None,
) -> dict:
    """Connect, greet, send one text goal, and collect messages until a terminal status.

    If ``executor`` is given, every streamed action line is also executed locally
    as soon as it arrives; execution results are recorded in ``executed``.
    If ``observer`` is given (an object with ``observe() -> dict``), the client
    sends a ``frame`` with that real-screen observation before the goal and
    after every executed action, driving the server's remote-screen loop.
    """
    result: dict = {
        "transport": transport,
        "welcome": None,
        "actions": [],
        "statuses": [],
        "executed": [],
        "observations": 0,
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

        if observer is not None:
            try:
                await conn.send(frame_message(observer.observe()))
                result["observations"] += 1
            except Exception as exc:
                result["error"] = {
                    "type": "error",
                    "code": "observer_error",
                    "message": f"{type(exc).__name__}: {exc}",
                }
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
                executed_action = None
                if executor is not None:
                    entry: dict = {"seq": msg.get("seq"), "line": msg["line"], "ok": True, "error": None}
                    try:
                        executed_action = executor.execute_line(msg["line"])
                    except Exception as exc:  # report and keep consuming the stream
                        entry["ok"] = False
                        entry["error"] = f"{type(exc).__name__}: {exc}"
                    result["executed"].append(entry)
                if observer is not None and msg["line"].strip() != "done":
                    try:
                        if executed_action is not None and executed_action.get("verb") == "open":
                            observation = _wait_for_app_observation(
                                observer, executed_action["name"]
                            )
                        else:
                            observation = observer.observe()
                        await conn.send(frame_message(observation))
                        result["observations"] += 1
                    except Exception as exc:
                        result["error"] = {
                            "type": "error",
                            "code": "observer_error",
                            "message": f"{type(exc).__name__}: {exc}",
                        }
                        break
            elif mtype == "status":
                result["statuses"].append(msg)
                if msg["state"] in ("idle", "stopped", "paused"):
                    result["final_status"] = msg
                    break
            elif mtype == "error":
                result["error"] = msg
                break

        final = result["final_status"]
        verified = final.get("usage", {}).get("verified") if final is not None else None
        result["ok"] = bool(
            result["error"] is None
            and final is not None
            and final["state"] == "idle"
            and (verified is True or (observer is not None and verified is None))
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
    parser.add_argument(
        "--execute",
        action="store_true",
        help="apply received action lines to this Mac's screen (macOS/CoreGraphics; "
        "requires Accessibility permission)",
    )
    parser.add_argument(
        "--observe",
        action="store_true",
        help="send real-screen observations from macOS System Events (frontmost app, "
        "windows, UI elements) so the server plans against the actual screen; "
        "requires Automation/Accessibility permission",
    )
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

    executor: ActionExecutor | None = None
    if args.execute:
        try:
            executor = ActionExecutor(make_driver())
        except ExecutorError as exc:
            print(f"--execute unavailable: {exc}", file=sys.stderr)
            return 3
        if args.observe:
            print(
                "WARNING: --execute applies the server's action lines to your real screen. "
                "With --observe the coordinates come from this Mac's live accessibility "
                "snapshot, but the model can still be wrong; stop with Ctrl+C.",
                file=sys.stderr,
            )
        else:
            print(
                "WARNING: --execute applies the server's action lines to your real screen. "
                "The server's actor observes its virtual desktop, not this Mac, so the "
                "coordinates are simulated and can hit arbitrary windows or launch apps. "
                "Stop with Ctrl+C.",
                file=sys.stderr,
            )

    observer = None
    if args.observe:
        try:
            observer = make_observer()
        except ObserverError as exc:
            print(f"--observe unavailable: {exc}", file=sys.stderr)
            return 3

    result = asyncio.run(
        run(
            args.host,
            args.port,
            goal,
            timeout=args.timeout,
            transport=args.transport,
            executor=executor,
            observer=observer,
        )
    )
    execution_failed = any(not entry["ok"] for entry in result.get("executed", []))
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
        for entry in result.get("executed", []):
            if entry["ok"]:
                print(f"EXEC {entry['seq']}: {entry['line']}")
            else:
                print(f"EXEC-ERROR {entry['seq']}: {entry['error']}")
        for status in result["statuses"]:
            print(f"STATUS state={status['state']} usage={status.get('usage', {})}")
        if result.get("error"):
            print(f"ERROR {result['error']['code']}: {result['error']['message']}")
        latency = result["latency"]
        print(f"LATENCY p50={latency['p50']}ms p95={latency['p95']}ms steps={latency['n']}")
        print(f"RESULT ok={result['ok']} steps={len(result['actions'])}")
    return 0 if (result["ok"] and not execution_failed) else 1


if __name__ == "__main__":
    sys.exit(main())
