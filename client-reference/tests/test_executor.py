import asyncio
import contextlib
import io
import sys
import unittest
from unittest import mock

from nebulaone_refclient.cli import main as refclient_main, run as refclient_run
from nebulaone_refclient.executor import (
    ActionExecutor,
    ExecutorError,
    QuartzDriver,
    make_driver,
    parse_key_combo,
)
from nebulaone_server.display import Display, global_pt
from nebulaone_server.dsl import ActionSyntaxError
from nebulaone_server.transport import NebulaServer
from nebulaone_server.virtual_desktop import build_tasks

TASKS = {task.id: task for task in build_tasks()}
DISPLAY = Display(id="main", bounds_pt=(0.0, 0.0, 1440.0, 900.0), scale=2.0)


class FakeDriver:
    def __init__(self, display=DISPLAY, fail_on=None):
        self._display = display
        self.calls = []
        self.fail_on = fail_on

    def _record(self, *call):
        if self.fail_on and call[0] == self.fail_on:
            raise ExecutorError(f"injected failure: {call[0]}")
        self.calls.append(call)

    def display(self):
        return self._display

    def pointer_move(self, x, y):
        self._record("move", x, y)

    def pointer_click(self, x, y, clicks):
        self._record("click", x, y, clicks)

    def scroll(self, direction, count):
        self._record("scroll", direction, count)

    def type_text(self, text):
        self._record("type", text)

    def open_app(self, name):
        self._record("open_app", name)

    def key(self, combo):
        self._record("key", combo)
        return parse_key_combo(combo)

    def wait(self, ms):
        self._record("wait", ms)


class ActionExecutorTests(unittest.TestCase):
    def setUp(self):
        self.driver = FakeDriver()
        self.executor = ActionExecutor(self.driver)

    def test_click_maps_normalized_to_global_points(self):
        action = self.executor.execute_line("click 500 250")
        self.assertEqual(action, {"verb": "click", "nx": 500, "ny": 250})
        x, y = global_pt(DISPLAY, 500, 250)
        self.assertEqual(self.driver.calls, [("click", x, y, 1)])
        # Retina scale: normalized 1000 maps inside the 1440x900 point screen.
        self.assertGreater(x, 0)
        self.assertLess(x, 1440)
        self.assertGreater(y, 0)
        self.assertLess(y, 900)

    def test_dblclick_and_move(self):
        self.executor.execute_line("dblclick 10 20")
        self.executor.execute_line("move 990 1000")
        x1, y1 = global_pt(DISPLAY, 10, 20)
        x2, y2 = global_pt(DISPLAY, 990, 1000)
        self.assertEqual(
            self.driver.calls,
            [("click", x1, y1, 2), ("move", x2, y2)],
        )

    def test_scroll_directions(self):
        for line in (
            "scroll up 3",
            "scroll down 12",
            "scroll left 1",
            "scroll right 100",
        ):
            self.executor.execute_line(line)
        self.assertEqual(
            self.driver.calls,
            [
                ("scroll", "up", 3),
                ("scroll", "down", 12),
                ("scroll", "left", 1),
                ("scroll", "right", 100),
            ],
        )

    def test_type_decodes_quoted_json_string(self):
        self.executor.execute_line('type "Hello, \\"Nebula\\" \\u00e9"')
        self.assertEqual(self.driver.calls, [("type", 'Hello, "Nebula" \u00e9')])

    def test_type_with_newlines_presses_enter_between_lines(self):
        self.executor.execute_line('type "Line one\\nLine two\\r\\nLine three\\n"')
        self.assertEqual(
            self.driver.calls,
            [
                ("type", "Line one"),
                ("key", "enter"),
                ("type", "Line two"),
                ("key", "enter"),
                ("type", "Line three"),
                ("key", "enter"),
            ],
        )

    def test_type_with_only_newline_sends_enter(self):
        self.executor.execute_line('type "\\n"')
        self.assertEqual(self.driver.calls, [("key", "enter")])

    def test_open_action_opens_app_through_driver(self):
        action = self.executor.execute_line('open "Notes"')
        self.assertEqual(action, {"verb": "open", "name": "Notes"})
        self.assertEqual(self.driver.calls, [("open_app", "Notes")])

    def test_key_and_wait_and_done(self):
        self.executor.execute_line("key ctrl+shift+s")
        self.executor.execute_line("wait 250")
        self.executor.execute_line("done")
        self.assertEqual(
            self.driver.calls,
            [("key", "ctrl+shift+s"), ("wait", 250)],
        )

    def test_invalid_line_raises_and_injects_nothing(self):
        with self.assertRaises(ActionSyntaxError):
            self.executor.execute_line("banana 1 2")
        with self.assertRaises(ActionSyntaxError):
            self.executor.execute_line("click 1001 0")
        with self.assertRaises(ActionSyntaxError):
            self.executor.execute_line('type not-quoted')
        self.assertEqual(self.driver.calls, [])


class KeyComboTests(unittest.TestCase):
    def test_single_key(self):
        spec = parse_key_combo("enter")
        self.assertEqual((spec.flags, spec.keycode), (0, 36))
        self.assertEqual(parse_key_combo("esc").keycode, 53)

    def test_modifiers(self):
        spec = parse_key_combo("ctrl+s")
        self.assertEqual((spec.flags, spec.keycode), (0x00040000, 1))
        spec = parse_key_combo("cmd+shift+z")
        self.assertEqual((spec.flags, spec.keycode), (0x00100000 | 0x00020000, 6))
        spec = parse_key_combo("alt+up")
        self.assertEqual((spec.flags, spec.keycode), (0x00080000, 126))
        spec = parse_key_combo("option+tab")
        self.assertEqual((spec.flags, spec.keycode), (0x00080000, 48))

    def test_unknown_or_malformed(self):
        for combo in ("hyper+s", "ctrl+nosuchkey", "ctrl+", "+s"):
            with self.subTest(combo=combo):
                with self.assertRaises(ExecutorError):
                    parse_key_combo(combo)


@unittest.skipIf(sys.platform == "darwin", "non-macOS behaviour")
class NonMacBackendTests(unittest.TestCase):
    def test_make_driver_raises_on_non_macos(self):
        with self.assertRaises(ExecutorError) as ctx:
            make_driver()
        self.assertIn("macOS", str(ctx.exception))

    def test_quartz_driver_rejects_other_platforms(self):
        with self.assertRaises(ExecutorError):
            QuartzDriver()


class ExecutorStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = NebulaServer(port=0)
        self.port = await self.server.start()

    async def asyncTearDown(self):
        await self.server.close()

    async def test_actions_execute_in_order_during_stream(self):
        driver = FakeDriver()
        task = TASKS["toggle_dark"]
        result = await refclient_run(
            "127.0.0.1",
            self.port,
            task.goal,
            timeout=5.0,
            transport="tcp",
            executor=ActionExecutor(driver),
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["executed"]), len(task.script))
        self.assertTrue(all(entry["ok"] for entry in result["executed"]))
        # Script is click, click, done: done has no driver call.
        expected = []
        for line in task.script:
            parts = line.split()
            if parts[0] == "click":
                expected.append(("click", *global_pt(DISPLAY, int(parts[1]), int(parts[2])), 1))
        self.assertEqual(driver.calls, expected)

    async def test_execution_failure_is_recorded_not_fatal(self):
        driver = FakeDriver(fail_on="click")
        result = await refclient_run(
            "127.0.0.1",
            self.port,
            TASKS["toggle_dark"].goal,
            timeout=5.0,
            transport="tcp",
            executor=ActionExecutor(driver),
        )
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["executed"][0]["ok"])
        self.assertIn("injected failure", result["executed"][0]["error"])
        # Later actions still ran.
        self.assertEqual(len(result["executed"]), len(TASKS["toggle_dark"].script))

    async def test_cli_execute_flag_uses_driver(self):
        driver = FakeDriver()
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch("nebulaone_refclient.cli.make_driver", return_value=driver):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = await asyncio.to_thread(
                    refclient_main,
                    ["--port", str(self.port), "--task", "toggle_dark", "--execute", "--transport", "tcp"],
                )
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("EXEC 1: click", text)
        self.assertIn("EXEC 2: click", text)
        self.assertIn("RESULT ok=True steps=2", text)
        self.assertEqual(len(driver.calls), 2)
        self.assertIn("WARNING: --execute", err.getvalue())

    async def test_cli_execute_unavailable_exits_3(self):
        err = io.StringIO()
        with mock.patch(
            "nebulaone_refclient.cli.make_driver", side_effect=ExecutorError("no backend")
        ):
            with contextlib.redirect_stderr(err):
                code = await asyncio.to_thread(
                    refclient_main,
                    ["--port", str(self.port), "--task", "toggle_dark", "--execute"],
                )
        self.assertEqual(code, 3)
        self.assertIn("--execute unavailable: no backend", err.getvalue())


if __name__ == "__main__":
    unittest.main()
