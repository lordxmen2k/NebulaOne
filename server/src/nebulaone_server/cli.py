"""NebulaOne server CLI: bench | preflight | serve | tasks."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

from .actor import OllamaActor
from .bench import format_report, run_bench
from .engine import ScriptedActor
from .ollama import DEFAULT_L1_MODEL, DEFAULT_OLLAMA_URL, OllamaClient, OllamaError
from .protocol import PROTOCOL_VERSION
from .transport import NebulaServer
from .virtual_desktop import build_tasks
from .vram import plan_for, query_gpu, stop_ollama
from .ws import WebSocketServer

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_VRAM = 3
EXIT_MODEL = 4


def _default_ollama_url() -> str:
    return os.environ.get("NEBULAONE_OLLAMA_URL", DEFAULT_OLLAMA_URL)


def _default_model() -> str:
    return os.environ.get("NEBULAONE_L1_MODEL", DEFAULT_L1_MODEL)


def _add_actor_options(parser: argparse.ArgumentParser, *, default_actor: str) -> None:
    parser.add_argument(
        "--actor",
        choices=("scripted", "llm"),
        default=default_actor,
        help=f"actor backend (default: {default_actor})",
    )
    parser.add_argument(
        "--ollama-url",
        default=_default_ollama_url(),
        help=f"Ollama base URL (default: {_default_ollama_url()})",
    )
    parser.add_argument(
        "--model",
        default=_default_model(),
        help=f"Ollama model for the L1 actor (default: {_default_model()})",
    )


def _build_actor(args: argparse.Namespace, tasks, *, warmup: bool = False):
    """Create the actor; for the LLM actor verify Ollama, the model, and warm it up."""
    if args.actor == "scripted":
        return ScriptedActor(tasks)
    client = OllamaClient(args.ollama_url, args.model)
    client.check()
    if warmup:
        started = time.perf_counter()
        client.warmup()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        print(f"model {args.model} warmed up in {elapsed_ms:.0f} ms", file=sys.stderr)
    return OllamaActor(client, tasks=tasks)


def _cmd_bench(args: argparse.Namespace) -> int:
    tasks = build_tasks()
    try:
        actor = _build_actor(args, tasks, warmup=True)
    except OllamaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_MODEL
    report = run_bench(tasks, actor)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
        if args.out:
            print(f"\nwrote {args.out}")
    return EXIT_OK if report["all_passed"] else EXIT_FAIL


def _cmd_preflight(args: argparse.Namespace) -> int:
    stopped: list[str] = []
    if args.stop_ollama:
        stopped = stop_ollama()
    gpu, error = query_gpu()
    payload: dict = {
        "gpu": asdict(gpu) if gpu is not None else None,
        "error": error,
        "stopped_ollama": stopped,
        "plan": plan_for(gpu.free_mib) if gpu is not None else None,
    }
    blocked = gpu is None or payload["plan"]["blocked"]
    if args.json:
        print(json.dumps(payload, indent=2))
        return EXIT_VRAM if blocked else EXIT_OK

    if gpu is None:
        print(f"GPU: unavailable - {error}")
        print("Cannot plan a local model tier without a working nvidia-smi GPU query.")
        return EXIT_VRAM
    print(
        f"GPU: {gpu.name} - {gpu.total_mib} MiB total, {gpu.used_mib} MiB used, "
        f"{gpu.free_mib} MiB free (driver {gpu.driver})"
    )
    if stopped:
        print(f"Stopped Ollama models: {', '.join(stopped)}")
    plan = payload["plan"]
    for tier in plan["tiers"]:
        mark = "FITS" if tier["fits"] else "no  "
        print(
            f"  Tier {tier['tier']} [{mark}] {tier['label']}: {tier['model']} "
            f"- needs >= {tier['min_free_mib']} MiB free (~{tier['est_vram']})"
        )
    print(plan["message"])
    return EXIT_VRAM if plan["blocked"] else EXIT_OK


def _cmd_tasks(args: argparse.Namespace) -> int:
    actor = ScriptedActor(build_tasks())
    for task in actor.tasks:
        print(f"{task.id}: {task.goal}")
        for line in task.script:
            print(f"    {line}")
    return EXIT_OK


def _activity_log(message: str) -> None:
    """Timestamped server activity line on stderr (keeps stdout for the banner)."""
    print(f"[{time.strftime('%H:%M:%S')}] {message}", file=sys.stderr, flush=True)


async def _serve(args: argparse.Namespace) -> int:
    tasks = build_tasks()
    try:
        actor = _build_actor(args, tasks, warmup=True)
    except OllamaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_MODEL

    log = None if getattr(args, "quiet", False) else _activity_log
    servers: list = []
    if args.transport in ("tcp", "both"):
        servers.append(
            NebulaServer(
                args.host,
                args.port,
                tasks,
                actor,
                max_steps=args.max_steps,
                log=log,
                observation_timeout=args.observation_timeout,
            )
        )
    if args.transport in ("ws", "both"):
        if args.transport == "ws":
            ws_port = args.ws_port if args.ws_port is not None else args.port
        else:
            if args.ws_port is not None:
                ws_port = args.ws_port
            else:
                ws_port = args.port + 1 if args.port != 0 else 0
        servers.append(
            WebSocketServer(
                args.host,
                ws_port,
                tasks,
                actor,
                max_steps=args.max_steps,
                log=log,
                observation_timeout=args.observation_timeout,
            )
        )

    started: list = []
    try:
        for server in servers:
            port = await server.start()
            started.append(server)
            if isinstance(server, WebSocketServer):
                scheme = "ws"
            else:
                scheme = "tcp"
            print(
                f"NebulaOne server listening on {scheme}://{args.host}:{port} "
                f"(protocol v{PROTOCOL_VERSION}, actor {server.actor.model}, "
                f"runtime {getattr(server.actor, 'runtime', '')})",
                flush=True,
            )
        await asyncio.Event().wait()
    finally:
        for server in started:
            await server.close()
    return EXIT_OK


def _cmd_serve(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_serve(args))
    except KeyboardInterrupt:
        print("\nserver stopped")
        return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nebulaone-server",
        description="NebulaOne local-first server (L1 actor loop, WebSocket protocol server, bench).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_bench = sub.add_parser(
        "bench", help="run the scripted tasks on the virtual desktop and print six-clock timings"
    )
    _add_actor_options(p_bench, default_actor="scripted")
    p_bench.add_argument("--json", action="store_true", help="print the report as JSON")
    p_bench.add_argument(
        "--out", default=None, help="also write the JSON report to this path (e.g. runs/bench.json)"
    )
    p_bench.set_defaults(func=_cmd_bench)

    p_pre = sub.add_parser("preflight", help="report free VRAM and which model tiers fit")
    p_pre.add_argument("--json", action="store_true", help="print the preflight result as JSON")
    p_pre.add_argument(
        "--stop-ollama", action="store_true", help="evict currently loaded Ollama models first"
    )
    p_pre.set_defaults(func=_cmd_preflight)

    p_serve = sub.add_parser("serve", help="run the NebulaOne protocol server")
    _add_actor_options(p_serve, default_actor="llm")
    p_serve.add_argument("--host", default="127.0.0.1", help="bind address (loopback by default)")
    p_serve.add_argument(
        "--transport",
        choices=("ws", "tcp", "both"),
        default="ws",
        help="wire transport (default: ws; tcp is the M0 NDJSON transport)",
    )
    p_serve.add_argument(
        "--port",
        type=int,
        default=8765,
        help="TCP port (ws/tcp; 0 picks a free port)",
    )
    p_serve.add_argument(
        "--ws-port",
        type=int,
        default=None,
        help="WebSocket port when --transport both (default: --port + 1)",
    )
    p_serve.add_argument(
        "--max-steps", type=int, default=20, help="maximum action lines per goal (default: 20)"
    )
    p_serve.add_argument(
        "--observation-timeout",
        type=float,
        default=10.0,
        help="seconds to wait for the client's next observation frame in remote-screen mode (default: 10)",
    )
    p_serve.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the per-event activity log on stderr (hello, goal, steps, errors)",
    )
    p_serve.set_defaults(func=_cmd_serve)

    p_tasks = sub.add_parser("tasks", help="list scripted tasks and their action scripts")
    p_tasks.set_defaults(func=_cmd_tasks)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
