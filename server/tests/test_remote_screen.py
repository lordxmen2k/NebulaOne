import asyncio
import json
import unittest

from nebulaone_refclient.cli import frame_message, hello_message
from nebulaone_server.actor import build_observation
from nebulaone_server.cli import build_parser
from nebulaone_server.protocol import ProtocolError, validate_message
from nebulaone_server.session import NebulaSession
from nebulaone_server.virtual_desktop import build_tasks

REMOTE_OBS = {
    "state": {
        "platform": "macos",
        "frontmost_app": "Notes",
        "focused_role": "text area",
        "text_focus": True,
        "open_windows": ["Notes"],
    },
    "a11y": [
        {"role": "window", "name": "Notes", "norm": [500, 400]},
        {"role": "text_area", "name": "", "norm": [500, 350]},
        {"role": "button", "name": "Save", "norm": [530, 95]},
    ],
}


class RecordingEpisode:
    def __init__(self, lines):
        self.lines = list(lines)
        self.observations = []

    def next_action(self, observation):
        self.observations.append(observation)
        if not self.lines:
            return iter(())
        line = self.lines.pop(0)

        def gen():
            yield line

        return gen()


class RemoteScreenActor:
    model = "remote-test"
    tier = "A"
    runtime = "remote-test"

    def __init__(self, lines):
        self.lines = list(lines)
        self.episode = None

    def known_task(self, goal):
        return None

    def begin(self, goal):
        self.episode = RecordingEpisode(self.lines)
        return self.episode


async def wait_for(predicate, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return predicate()


class RemoteObservationProtocolTests(unittest.TestCase):
    def test_frame_with_observation_passes_validation(self):
        msg = frame_message(REMOTE_OBS)
        self.assertEqual(validate_message(msg, "c2s"), "frame")
        self.assertEqual(msg["observation"]["state"]["frontmost_app"], "Notes")

    def test_frame_with_non_dict_observation_rejected(self):
        with self.assertRaises(ProtocolError):
            validate_message(
                {"type": "frame", "ts": 1.0, "display_id": "main", "observation": [1, 2]}
            )

    def test_observation_builder_accepts_client_state_and_elements(self):
        text = build_observation("click save", REMOTE_OBS, first=True)
        lines = text.splitlines()
        self.assertEqual(lines[0], "Goal: click save")
        state = json.loads(lines[1][len("State: "):])
        self.assertEqual(state["frontmost_app"], "Notes")
        self.assertTrue(state["text_focus"])
        self.assertIn('- window "Notes" -> click 500 400', lines)
        self.assertIn('- button "Save" -> click 530 95', lines)
        self.assertEqual(lines[-1], "Next action line:")

    def test_observation_builder_accepts_elements_alias(self):
        obs = {"state": {"frontmost_app": "X"}, "elements": [{"role": "button", "name": "OK", "norm": [1, 2]}]}
        text = build_observation("goal", obs, first=False)
        self.assertIn('- button "OK" -> click 1 2', text)

    def test_serve_observation_timeout_default_and_override(self):
        self.assertEqual(build_parser().parse_args(["serve"]).observation_timeout, 10.0)
        args = build_parser().parse_args(["serve", "--observation-timeout", "2.5"])
        self.assertEqual(args.observation_timeout, 2.5)


class RemoteSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.logs: list[str] = []
        self.sent: list[dict] = []
        self.actor = RemoteScreenActor(["click 500 500", 'type "hello"', "done"])
        self.session = NebulaSession(
            actor=self.actor,
            tasks=build_tasks(),
            observation_timeout=1.0,
            log=self.logs.append,
        )

        async def send(msg):
            self.sent.append(msg)

        await self.session.start(send)
        await self.session.receive(hello_message("remote-test"))

    async def _send_frame(self, obs):
        await self.session.receive(frame_message(obs))

    def _actions(self):
        return [m for m in self.sent if m["type"] == "action"]

    async def test_closed_loop_uses_client_observations_and_waits_for_fresh_ones(self):
        obs1 = REMOTE_OBS
        obs2 = {"state": {"frontmost_app": "Notes", "text_focus": True, "step": 2}, "a11y": []}
        obs3 = {"state": {"frontmost_app": "Notes", "text_focus": True, "step": 3}, "a11y": []}
        await self._send_frame(obs1)
        await self.session.receive({"type": "text", "ts": 0, "text": "do the thing"})
        self.assertTrue(await wait_for(lambda: len(self._actions()) >= 1))
        self.assertEqual(self._actions()[0]["line"], "click 500 500")
        # The session must wait for the next observation rather than emitting step 2.
        await asyncio.sleep(0.05)
        self.assertEqual(len(self._actions()), 1)
        await self._send_frame(obs2)
        self.assertTrue(await wait_for(lambda: len(self._actions()) >= 2))
        self.assertEqual(self._actions()[1]["line"], 'type "hello"')
        await self._send_frame(obs3)
        self.assertTrue(await wait_for(lambda: len(self._actions()) >= 3))
        self.assertEqual(self._actions()[2]["line"], "done")
        self.assertTrue(
            await wait_for(
                lambda: any(
                    m["type"] == "status" and m["state"] == "idle" for m in self.sent
                )
            )
        )
        final = next(m for m in self.sent if m["type"] == "status" and m["state"] == "idle")
        self.assertEqual(final["usage"], {"task": None, "steps": 3, "verified": None})
        # Each step saw the latest client observation, in order.
        seen = self.actor.episode.observations
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[0], obs1)
        self.assertEqual(seen[1], obs2)
        self.assertEqual(seen[2], obs3)
        # The virtual desktop was not mutated in remote mode.
        snapshot = self.session.desktop.snapshot()
        self.assertEqual(snapshot["open_windows"], [])
        text = "\n".join(self.logs)
        self.assertIn("task=remote-screen", text)
        self.assertIn("frame session=", text)
        self.assertIn("observation elements=3", text)
        self.assertIn("goal done", text)
        self.assertIn("verified=None", text)

    async def test_missing_observation_frame_times_out(self):
        session = NebulaSession(
            actor=RemoteScreenActor(["click 100 100", "click 200 200"]),
            tasks=build_tasks(),
            observation_timeout=0.15,
            log=self.logs.append,
        )
        sent: list[dict] = []

        async def send(msg):
            sent.append(msg)

        await session.start(send)
        await session.receive(hello_message("remote-test"))
        await session.receive(frame_message(REMOTE_OBS))
        await session.receive({"type": "text", "ts": 0, "text": "go"})
        self.assertTrue(
            await wait_for(
                lambda: any(
                    m["type"] == "error" and m["code"] == "observation_timeout" for m in sent
                ),
                timeout=2.0,
            )
        )
        self.assertEqual(len([m for m in sent if m["type"] == "action"]), 1)
        self.assertFalse(any(m["type"] == "status" and m["state"] == "idle" for m in sent))
        self.assertIn("code=observation_timeout", "\n".join(self.logs))

    async def test_frame_without_observation_does_not_switch_to_remote_mode(self):
        # A plain frame (no observation) leaves the virtual-desktop path active.
        await self.session.receive({"type": "frame", "ts": 1.0, "display_id": "main"})
        self.assertIsNone(self.session.remote_observation)

    async def test_repeated_action_on_unchanged_observation_stops_without_reexecuting(self):
        logs: list[str] = []
        actor = RemoteScreenActor(['type "hello"', 'type "hello"', 'type "hello"'])
        session = NebulaSession(
            actor=actor, tasks=build_tasks(), observation_timeout=1.0, log=logs.append
        )
        sent: list[dict] = []

        async def send(msg):
            sent.append(msg)

        await session.start(send)
        await session.receive(hello_message("remote-test"))
        obs = {"state": {"frontmost_app": "TextEdit", "text_focus": False}, "a11y": []}
        await session.receive(frame_message(obs))
        await session.receive({"type": "text", "ts": 0, "text": "type hello"})
        actions = lambda: [m for m in sent if m["type"] == "action"]  # noqa: E731
        self.assertTrue(await wait_for(lambda: len(actions()) == 1))
        # Identical frame (screen did not change) -> the model repeats the line.
        await session.receive(frame_message(obs))
        self.assertTrue(
            await wait_for(
                lambda: any(m["type"] == "status" and m["state"] == "idle" for m in sent)
            )
        )
        await asyncio.sleep(0.05)
        # Executed exactly once, then the server ended the goal instead of looping.
        self.assertEqual([a["line"] for a in actions()], ['type "hello"'])
        self.assertEqual(len(actor.episode.observations), 2)
        final = next(m for m in sent if m["type"] == "status" and m["state"] == "idle")
        self.assertEqual(
            final["usage"],
            {"task": None, "steps": 1, "verified": None, "stopped": "repeated_action"},
        )
        text = "\n".join(logs)
        self.assertIn("repeated action", text)
        self.assertIn("stopped=repeated_action", text)

    async def test_remote_goal_naming_app_emits_open_before_actor_step(self):
        logs: list[str] = []
        actor = RemoteScreenActor(['type "hi"', "done"])
        session = NebulaSession(
            actor=actor, tasks=build_tasks(), observation_timeout=1.0, log=logs.append
        )
        sent: list[dict] = []

        async def send(msg):
            sent.append(msg)

        await session.start(send)
        await session.receive(hello_message("remote-test"))
        terminal_obs = {"state": {"frontmost_app": "Terminal"}, "a11y": []}
        notes_obs = {"state": {"frontmost_app": "Notes", "text_focus": True}, "a11y": []}
        later_obs = {"state": {"frontmost_app": "Notes", "text_focus": True, "step": 2}, "a11y": []}
        await session.receive(frame_message(terminal_obs))
        await session.receive({"type": "text", "ts": 0, "text": "use Notes to type hi"})
        actions = lambda: [m for m in sent if m["type"] == "action"]  # noqa: E731
        self.assertTrue(await wait_for(lambda: len(actions()) == 1))
        self.assertEqual(actions()[0]["line"], 'open "Notes"')
        self.assertEqual(actions()[0]["seq"], 1)
        # No model step happens until the client sends a fresh observation.
        self.assertEqual(actor.episode.observations, [])
        await session.receive(frame_message(notes_obs))
        self.assertTrue(await wait_for(lambda: len(actions()) == 2))
        self.assertEqual(actions()[1]["line"], 'type "hi"')
        await session.receive(frame_message(later_obs))
        self.assertTrue(await wait_for(lambda: len(actions()) == 3))
        self.assertEqual(actions()[2]["line"], "done")
        self.assertTrue(
            await wait_for(
                lambda: any(m["type"] == "status" and m["state"] == "idle" for m in sent)
            )
        )
        final = next(m for m in sent if m["type"] == "status" and m["state"] == "idle")
        self.assertEqual(final["usage"], {"task": None, "steps": 3, "verified": None})
        # The model's first observation is the freshly opened app.
        seen = actor.episode.observations
        self.assertEqual([o["state"]["frontmost_app"] for o in seen], ["Notes", "Notes"])
        self.assertIn("auto-open from goal", "\n".join(logs))

    async def test_repeated_action_after_observation_changed_is_executed(self):
        logs: list[str] = []
        actor = RemoteScreenActor(["click 100 100", "click 100 100", "done"])
        session = NebulaSession(
            actor=actor, tasks=build_tasks(), observation_timeout=1.0, log=logs.append
        )
        sent: list[dict] = []

        async def send(msg):
            sent.append(msg)

        await session.start(send)
        await session.receive(hello_message("remote-test"))
        await session.receive(frame_message({"state": {"step": 1}, "a11y": []}))
        await session.receive({"type": "text", "ts": 0, "text": "click twice"})
        actions = lambda: [m for m in sent if m["type"] == "action"]  # noqa: E731
        self.assertTrue(await wait_for(lambda: len(actions()) == 1))
        await session.receive(frame_message({"state": {"step": 2}, "a11y": []}))
        self.assertTrue(await wait_for(lambda: len(actions()) == 2))
        await session.receive(frame_message({"state": {"step": 3}, "a11y": []}))
        self.assertTrue(await wait_for(lambda: len(actions()) == 3))
        self.assertEqual([a["line"] for a in actions()], ["click 100 100", "click 100 100", "done"])
        self.assertTrue(
            await wait_for(
                lambda: any(m["type"] == "status" and m["state"] == "idle" for m in sent)
            )
        )
        final = next(m for m in sent if m["type"] == "status" and m["state"] == "idle")
        self.assertEqual(final["usage"], {"task": None, "steps": 3, "verified": None})


if __name__ == "__main__":
    unittest.main()
