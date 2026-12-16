import asyncio
import contextlib
import io
import sys
import unittest
from unittest import mock

from nebulaone_refclient.cli import (
    _wait_for_app_observation,
    frame_message,
    main as refclient_main,
    run as refclient_run,
)
from nebulaone_refclient.executor import ActionExecutor
from nebulaone_refclient.observer import (
    MacObserver,
    ObserverError,
    frontmost_matches,
    make_observer,
    parse_observer_output,
)
from nebulaone_server.display import Display, global_pt
from nebulaone_server.protocol import validate_message
from nebulaone_server.ws import WebSocketServer

SAMPLE_OUTPUT = """APP|Notes
FOCUS|text area
WIN|Notes|100|100|800|600
EL|button|Save|500|80|60|30
EL|text area||400|300|200|100
EL|text field|Search|10|10|100|30
EL|broken row
EL|button|NaN|abc|1|1|1
"""

DISPLAY = Display(id="main", bounds_pt=(0.0, 0.0, 1000.0, 1000.0), scale=1.0)


class ObserverParseTests(unittest.TestCase):
    def test_parses_state_and_elements_with_normalized_centers(self):
        obs = parse_observer_output(SAMPLE_OUTPUT, 1000.0, 1000.0)
        state = obs["state"]
        self.assertEqual(state["frontmost_app"], "Notes")
        self.assertEqual(state["focused_role"], "text area")
        self.assertTrue(state["text_focus"])
        self.assertEqual(state["open_windows"], ["Notes"])
        self.assertEqual(
            obs["a11y"],
            [
                {"role": "window", "name": "Notes", "norm": [500, 400]},
                {"role": "button", "name": "Save", "norm": [530, 95]},
                {"role": "text_area", "name": "", "norm": [500, 350]},
                {"role": "text_area", "name": "Search", "norm": [60, 25]},
            ],
        )

    def test_normalizes_against_display_size_and_clamps(self):
        obs = parse_observer_output(
            "APP|X\nWIN|W|0|0|2000|2000\nEL|button|Off|5000|5000|10|10\n", 1000.0, 500.0
        )
        self.assertEqual(obs["a11y"][0]["norm"], [1000, 1000])
        self.assertEqual(obs["a11y"][1]["norm"], [1000, 1000])

    def test_text_focus_false_when_focus_is_button(self):
        obs = parse_observer_output("APP|Finder\nFOCUS|button\n", 1000.0, 1000.0)
        self.assertFalse(obs["state"]["text_focus"])

    def test_text_entry_area_role_marks_text_focus_and_reads_value(self):
        # macOS 26 reports "text entry area" for TextEdit/Terminal text fields.
        obs = parse_observer_output(
            "APP|TextEdit\nFOCUS|text entry area|AXTextArea\nVAL|Hello, Nebula\n",
            1000.0,
            1000.0,
        )
        self.assertTrue(obs["state"]["text_focus"])
        self.assertEqual(obs["state"]["focused_role"], "text entry area")
        self.assertEqual(obs["state"]["focused_text"], "Hello, Nebula")

    def test_focus_ax_role_marks_text_focus_when_description_missing(self):
        obs = parse_observer_output("APP|TextEdit\nFOCUS||AXTextArea\n", 1000.0, 1000.0)
        self.assertTrue(obs["state"]["text_focus"])
        self.assertEqual(obs["state"]["focused_role"], "AXTextArea")

    def test_val_line_truncates_and_joins_pipe_parts(self):
        obs = parse_observer_output("APP|X\nVAL|" + "x" * 400 + "\n", 1000.0, 1000.0)
        self.assertEqual(len(obs["state"]["focused_text"]), 240)
        obs2 = parse_observer_output("APP|X\nVAL|left|right\n", 1000.0, 1000.0)
        self.assertEqual(obs2["state"]["focused_text"], "left right")
        self.assertNotIn("focused_text", parse_observer_output("APP|X\n", 1000.0, 1000.0)["state"])

    def test_roles_mapped(self):
        out = "\n".join(
            [
                "EL|button|A|0|0|10|10",
                "EL|text field||0|0|10|10",
                "EL|pop up button|Menu|0|0|10|10",
                "EL|checkbox|Dark|0|0|10|10",
                "EL|static text|Hi|0|0|10|10",
                "EL|image|Logo|0|0|10|10",
                "EL|slider|Vol|0|0|10|10",
                "EL|text entry area||0|0|10|10",
                "EL|scroll bar|S|0|0|10|10",
            ]
        )
        roles = [el["role"] for el in parse_observer_output(out, 1000.0, 1000.0)["a11y"]]
        self.assertEqual(
            roles,
            [
                "button", "text_area", "popup", "checkbox", "text", "image",
                "slider", "text_area", "scroll_bar",
            ],
        )

    def test_invalid_display_size_raises(self):
        with self.assertRaises(ObserverError):
            parse_observer_output("", 0.0, 100.0)
        with self.assertRaises(ObserverError):
            parse_observer_output("", float("nan"), 100.0)

    def test_frame_message_is_valid_protocol(self):
        obs = parse_observer_output(SAMPLE_OUTPUT, 1000.0, 1000.0)
        msg = frame_message(obs)
        self.assertEqual(validate_message(msg, "c2s"), "frame")
        self.assertEqual(msg["observation"]["state"]["frontmost_app"], "Notes")


@unittest.skipIf(sys.platform == "darwin", "non-macOS behaviour")
class NonMacObserverTests(unittest.TestCase):
    def test_make_observer_raises_off_macos(self):
        with self.assertRaises(ObserverError) as ctx:
            make_observer()
        self.assertIn("macOS", str(ctx.exception))

    def test_mac_observer_rejects_other_platforms(self):
        with self.assertRaises(ObserverError):
            MacObserver()


class StubObserver:
    def __init__(self, observations):
        self.observations = list(observations)
        self.calls = 0

    def observe(self):
        obs = self.observations[min(self.calls, len(self.observations) - 1)]
        self.calls += 1
        return obs


class RecordingDriver:
    def __init__(self):
        self.calls = []

    def display(self):
        return DISPLAY

    def pointer_move(self, x, y):
        self.calls.append(("move", x, y))

    def pointer_click(self, x, y, clicks):
        self.calls.append(("click", x, y, clicks))

    def scroll(self, direction, count):
        self.calls.append(("scroll", direction, count))

    def type_text(self, text):
        self.calls.append(("type", text))

    def open_app(self, name):
        self.calls.append(("open_app", name))

    def key(self, combo):
        self.calls.append(("key", combo))

    def wait(self, ms):
        self.calls.append(("wait", ms))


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


class RemoteActor:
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


def _obs(step):
    return {
        "state": {
            "platform": "macos",
            "frontmost_app": "Notes",
            "focused_role": "text area" if step > 1 else "window",
            "text_focus": step > 1,
            "open_windows": ["Notes"],
            "step": step,
        },
        "a11y": [{"role": "button", "name": f"B{step}", "norm": [500, 500]}],
    }


class RemoteLoopEndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.actor = RemoteActor(["click 500 500", 'type "hello"', "done"])
        self.server = WebSocketServer(actor=self.actor, port=0, observation_timeout=1.0)
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    async def test_client_observes_executes_and_reobserves_until_done(self):
        observer = StubObserver([_obs(1), _obs(2), _obs(3), _obs(4)])
        driver = RecordingDriver()
        result = await refclient_run(
            "127.0.0.1",
            self.port,
            "click the button",
            timeout=5.0,
            transport="ws",
            executor=ActionExecutor(driver),
            observer=observer,
        )
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["error"])
        self.assertEqual([a["line"] for a in result["actions"]], ["click 500 500", 'type "hello"', "done"])
        final = result["final_status"]
        self.assertEqual(final["state"], "idle")
        self.assertEqual(final["usage"], {"task": None, "steps": 3, "verified": None})
        # One observation before the goal + one after each non-done action.
        self.assertEqual(observer.calls, 3)
        self.assertEqual(result["observations"], 3)
        seen = self.actor.episode.observations
        self.assertEqual([o["state"]["step"] for o in seen], [1, 2, 3])
        x, y = global_pt(DISPLAY, 500, 500)
        self.assertEqual(
            driver.calls,
            [("click", x, y, 1), ("type", "hello")],
        )
        self.assertEqual(len(result["executed"]), 3)
        self.assertTrue(all(e["ok"] for e in result["executed"]))

    async def test_cli_observe_flag_runs_remote_loop(self):
        actor = RemoteActor(["click 500 500", "done"])
        server = WebSocketServer(actor=actor, port=0, observation_timeout=1.0)
        port = await server.start()
        try:
            observer = StubObserver([_obs(1), _obs(2)])
            out = io.StringIO()
            with mock.patch("nebulaone_refclient.cli.make_observer", return_value=observer):
                with contextlib.redirect_stdout(out):
                    code = await asyncio.to_thread(
                        refclient_main,
                        ["--port", str(port), "--goal", "click it", "--observe"],
                    )
            self.assertEqual(code, 0, out.getvalue())
            text = out.getvalue()
            self.assertIn("ACTION 1: click 500 500", text)
            self.assertIn("RESULT ok=True steps=2", text)
            self.assertEqual(observer.calls, 2)
        finally:
            await server.close()

    async def test_cli_observe_unavailable_exits_3(self):
        err = io.StringIO()
        with mock.patch(
            "nebulaone_refclient.cli.make_observer", side_effect=ObserverError("no macOS")
        ):
            with contextlib.redirect_stderr(err):
                code = await asyncio.to_thread(
                    refclient_main, ["--port", str(self.port), "--goal", "click it", "--observe"]
                )
        self.assertEqual(code, 3)
        self.assertIn("--observe unavailable: no macOS", err.getvalue())

    async def test_observer_error_mid_run_is_reported(self):
        class FailingObserver:
            def __init__(self):
                self.calls = 0

            def observe(self):
                self.calls += 1
                if self.calls > 1:
                    raise ObserverError("System Events denied")
                return _obs(1)

        result = await refclient_run(
            "127.0.0.1",
            self.port,
            "click it",
            timeout=5.0,
            transport="ws",
            observer=FailingObserver(),
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "observer_error")
        self.assertIn("System Events denied", result["error"]["message"])


class FrontmostMatchTests(unittest.TestCase):
    def test_frontmost_matches(self):
        self.assertTrue(frontmost_matches("TextEdit", "TextEdit"))
        self.assertTrue(frontmost_matches("notes", "Notes"))
        self.assertTrue(frontmost_matches("TextEdit.app", "TextEdit"))
        self.assertTrue(frontmost_matches("Visual Studio Code", "Code"))
        self.assertFalse(frontmost_matches("Notes", "Terminal"))
        self.assertFalse(frontmost_matches("", "Notes"))
        self.assertFalse(frontmost_matches("Notes", ""))


def _obs_app(name):
    return {"state": {"frontmost_app": name}, "a11y": []}


class WaitForAppTests(unittest.TestCase):
    def test_polls_until_opened_app_is_frontmost(self):
        obs = StubObserver([_obs_app("Terminal"), _obs_app("Terminal"), _obs_app("Notes")])
        result = _wait_for_app_observation(obs, "Notes", timeout=2.0, poll=0.01)
        self.assertEqual(result["state"]["frontmost_app"], "Notes")
        self.assertEqual(obs.calls, 3)

    def test_returns_last_observation_after_timeout(self):
        obs = StubObserver([_obs_app("Terminal")])
        result = _wait_for_app_observation(obs, "Notes", timeout=0.05, poll=0.01)
        self.assertEqual(result["state"]["frontmost_app"], "Terminal")
        self.assertGreaterEqual(obs.calls, 2)


class OpenActionFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.actor = RemoteActor(['open "Notes"', 'type "hello"', "done"])
        self.server = WebSocketServer(actor=self.actor, port=0, observation_timeout=2.0)
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    async def test_open_action_opens_app_and_waits_for_it_before_observing(self):
        before = {"state": {"frontmost_app": "Terminal", "text_focus": False}, "a11y": []}
        after_open = {"state": {"frontmost_app": "Notes", "text_focus": True}, "a11y": []}
        later = {"state": {"frontmost_app": "Notes", "text_focus": True, "step": 2}, "a11y": []}
        obs = StubObserver([before, after_open, later])
        driver = RecordingDriver()
        result = await refclient_run(
            "127.0.0.1",
            self.port,
            "type hello",
            timeout=5.0,
            transport="ws",
            executor=ActionExecutor(driver),
            observer=obs,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            [a["line"] for a in result["actions"]], ['open "Notes"', 'type "hello"', "done"]
        )
        self.assertEqual(driver.calls[0], ("open_app", "Notes"))
        seen = self.actor.episode.observations
        self.assertEqual(seen[0]["state"]["frontmost_app"], "Terminal")
        # The frame after `open` is only sent once Notes is frontmost.
        self.assertEqual(seen[1]["state"]["frontmost_app"], "Notes")
        self.assertEqual(seen[2]["state"].get("step"), 2)
        self.assertEqual(obs.calls, 3)


if __name__ == "__main__":
    unittest.main()
