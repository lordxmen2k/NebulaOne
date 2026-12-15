"""Actors: the scripted M0 stand-in and the shared per-episode protocol.

An actor exposes:
  model, runtime, tier      - identity for the server manifest and reports
  begin(goal)               - start an episode; raises UnknownGoalError if unsupported
  known_task(goal)          - the matching scripted task for verification, or None

An episode exposes:
  next_action(observation)  - iterator yielding the next DSL action line for this
                              observation (actors may stream internally but yield at
                              most one complete, validated line per call). It yields
                              nothing when the episode has no more actions.
"""

from __future__ import annotations

from .virtual_desktop import Task, build_tasks


class UnknownGoalError(LookupError):
    """No scripted task matches the requested goal."""


class ActorError(RuntimeError):
    """The actor could not produce a valid action line."""


def find_task(tasks: list[Task], goal: str) -> Task | None:
    """Match a goal by exact task goal text or task id."""
    text = goal.strip()
    for task in tasks:
        if task.goal == text or task.id == text:
            return task
    return None


def first_line(iterator) -> str | None:
    """Take the first yielded line and close the iterator; None when exhausted."""
    try:
        return next(iterator)
    except StopIteration:
        return None
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            close()


class ScriptedEpisode:
    """Replays a task's deterministic action script, one line per observation."""

    def __init__(self, task: Task) -> None:
        self.task = task
        self._lines = iter(task.script)

    def next_action(self, observation: dict):
        try:
            line = next(self._lines)
        except StopIteration:
            return
        yield line


class ScriptedActor:
    """Stand-in for the L1 actor. Zero-inference: resolves goals from the task table."""

    model = "scripted-v0"
    runtime = "scripted (M0)"
    tier = "A"

    def __init__(self, tasks: list[Task] | None = None) -> None:
        self.tasks = list(tasks) if tasks is not None else build_tasks()
        self._by_goal = {task.goal: task for task in self.tasks}
        self._by_id = {task.id: task for task in self.tasks}

    def known_task(self, goal: str) -> Task | None:
        return find_task(self.tasks, goal)

    def resolve(self, goal: str) -> Task:
        task = self.known_task(goal)
        if task is None:
            known = ", ".join(task.id for task in self.tasks)
            raise UnknownGoalError(f"no scripted task matches {goal!r}; known task ids: {known}")
        return task

    def begin(self, goal: str) -> ScriptedEpisode:
        return ScriptedEpisode(self.resolve(goal))

    def plan(self, goal: str) -> list[str]:
        return list(self.resolve(goal).script)
