"""Bench harness: tasks on the virtual desktop driven by an actor, with six-clock timing.

Clocks recorded:
  observe      - snapshot the desktop (every snapshot taken)
  infer        - the actor produces the next complete action line (streaming allowed)
  dispatch     - parse the action line and apply it to the desktop
  app_response - the app/desktop produces a new observable state
  feedback     - compare the new state against the previous one
  transport    - encode + decode one action message through the wire codec

Per-step latency (`step`) is the wall time from taking the observation to
finishing bookkeeping for the action produced from it.
"""

from __future__ import annotations

import json
import math
import time

from .actor import OllamaActor
from .dsl import parse_action
from .engine import ActorError, ScriptedActor, UnknownGoalError, first_line
from .ollama import OllamaError
from .protocol import decode_message, encode_message
from .virtual_desktop import Task, VirtualDesktop, build_tasks

CLOCK_NAMES = ("observe", "transport", "infer", "dispatch", "app_response", "feedback")
DESKTOP_NAME = "virtual-1440x900"
DEFAULT_MAX_STEPS = 20
ACTOR_ERRORS = (ActorError, UnknownGoalError, OllamaError)


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile (deterministic, no interpolation)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 4)


def _summary(values: list[float]) -> dict:
    return {
        "p50": round(percentile(values, 50), 4),
        "p95": round(percentile(values, 95), 4),
        "n": len(values),
    }


def run_bench(
    tasks: list[Task] | None = None,
    actor: ScriptedActor | OllamaActor | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> dict:
    if max_steps < 1:
        raise ValueError("max_steps must be >= 1")
    task_list = list(tasks) if tasks is not None else build_tasks()
    actor = actor or ScriptedActor(task_list)
    clocks: dict[str, list[float]] = {name: [] for name in CLOCK_NAMES}
    step_walls: list[float] = []
    task_reports: list[dict] = []

    for task in task_list:
        desktop = VirtualDesktop()
        wall_start = time.perf_counter()
        steps = 0
        done = False
        error: str | None = None
        prev_fp = json.dumps(desktop.snapshot(), sort_keys=True)
        try:
            episode = actor.begin(task.goal)
        except ACTOR_ERRORS as exc:
            episode = None
            error = f"{type(exc).__name__}: {exc}"

        if episode is not None:
            hit_limit = True
            try:
                for _ in range(max_steps):
                    step_start = time.perf_counter()
                    t = time.perf_counter()
                    snapshot = desktop.snapshot()
                    clocks["observe"].append(_ms(t))

                    t = time.perf_counter()
                    line = first_line(episode.next_action(snapshot))
                    infer_ms = _ms(t)
                    if line is None:
                        hit_limit = False
                        break
                    clocks["infer"].append(infer_ms)

                    steps += 1
                    t = time.perf_counter()
                    action = parse_action(line)
                    desktop.apply(action)
                    clocks["dispatch"].append(_ms(t))

                    t = time.perf_counter()
                    snapshot = desktop.snapshot()
                    clocks["app_response"].append(_ms(t))

                    t = time.perf_counter()
                    fingerprint = json.dumps(snapshot, sort_keys=True)
                    _changed = fingerprint != prev_fp
                    prev_fp = fingerprint
                    clocks["feedback"].append(_ms(t))

                    t = time.perf_counter()
                    raw = encode_message({"type": "action", "line": line, "seq": steps}, direction="s2c")
                    decode_message(raw, direction="s2c")
                    clocks["transport"].append(_ms(t))

                    step_walls.append(_ms(step_start))

                    if action["verb"] == "done":
                        done = True
                        hit_limit = False
                        break
                if hit_limit:
                    error = f"step limit reached ({max_steps})"
            except ACTOR_ERRORS as exc:
                error = f"{type(exc).__name__}: {exc}"

        success = bool(error is None and task.verify(desktop))
        wall_ms = round((time.perf_counter() - wall_start) * 1000.0, 4)
        task_reports.append(
            {
                "id": task.id,
                "goal": task.goal,
                "steps": steps,
                "done": done,
                "success": success,
                "error": error,
                "wall_ms": wall_ms,
            }
        )

    summary = {name: _summary(clocks[name]) for name in CLOCK_NAMES}
    return {
        "model": actor.model,
        "runtime": getattr(actor, "runtime", ""),
        "desktop": DESKTOP_NAME,
        "tasks": task_reports,
        "clocks": summary,
        "step": _summary(step_walls),
        "steps": sum(report["steps"] for report in task_reports),
        "all_passed": all(report["success"] for report in task_reports),
    }


def format_report(report: dict) -> str:
    lines = [
        f"NebulaOne bench - {report['desktop']} - actor {report['model']} ({report.get('runtime', '')})",
        "",
        f"{'Task':<22} {'Steps':>5}  {'Done':<5} {'Result':<6} {'Wall ms':>10}",
    ]
    for task in report["tasks"]:
        lines.append(
            f"{task['id']:<22} {task['steps']:>5}  {'yes' if task['done'] else 'no':<5} "
            f"{'PASS' if task['success'] else 'FAIL':<6} {task['wall_ms']:>10.4f}"
        )
        if task.get("error"):
            lines.append(f"    error: {task['error']}")
    lines.extend(["", f"{'Clock':<14} {'p50 (ms)':>10} {'p95 (ms)':>10} {'n':>4}"])
    for name in CLOCK_NAMES:
        clock = report["clocks"][name]
        lines.append(f"{name:<14} {clock['p50']:>10.4f} {clock['p95']:>10.4f} {clock['n']:>4}")
    step = report["step"]
    lines.append("")
    lines.append(
        f"Step latency (observe to end of step): p50 {step['p50']:.4f} ms, "
        f"p95 {step['p95']:.4f} ms, n={step['n']}"
    )
    passed = sum(1 for task in report["tasks"] if task["success"])
    lines.extend(
        [
            "",
            f"RESULT: {'ALL PASSED' if report['all_passed'] else 'FAILED'} "
            f"({passed}/{len(report['tasks'])} tasks, {report['steps']} steps)",
        ]
    )
    return "\n".join(lines)
