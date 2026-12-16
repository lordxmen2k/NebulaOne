import json
import unittest

from nebulaone_server.actor import (
    SYSTEM_PROMPT,
    ActionLineExtractor,
    OllamaActor,
    build_observation,
)
from nebulaone_server.engine import ActorError
from nebulaone_server.ollama import OllamaError
from nebulaone_server.virtual_desktop import ICONS, VirtualDesktop, build_tasks


def notes_observation() -> dict:
    return VirtualDesktop().snapshot()


class FakeOllamaClient:
    """In-memory stand-in for OllamaClient: replays queued stream chunks."""

    base_url = "http://stub:11434"
    model = "fake-l1"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.yielded = 0
        self.closed = 0

    def chat_stream(self, messages, *, options=None, stop=None):
        self.calls.append(
            {
                "messages": [dict(m) for m in messages],
                "options": dict(options or {}),
                "stop": stop,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        chunks = [item] if isinstance(item, str) else list(item)
        try:
            for chunk in chunks:
                self.yielded += 1
                yield chunk
        finally:
            self.closed += 1


class ActionLineExtractorTests(unittest.TestCase):
    def test_emits_valid_lines_split_across_chunks(self):
        ext = ActionLineExtractor()
        out = []
        for chunk in ["cli", "ck 57", " 91\n", 'type "Hi"\n']:
            out.extend(ext.feed(chunk))
        self.assertEqual(out, ["click 57 91", 'type "Hi"'])
        self.assertEqual(ext.finish(), [])

    def test_skips_prose_and_code_fences(self):
        ext = ActionLineExtractor()
        text = "```\nclick 1 2\n```\nHere you go:\nclick 3 4\n"
        self.assertEqual(ext.feed(text), ["click 1 2", "click 3 4"])

    def test_finish_flushes_trailing_line_without_newline(self):
        ext = ActionLineExtractor()
        self.assertEqual(ext.feed("do"), [])
        self.assertEqual(ext.feed("ne"), [])
        self.assertEqual(ext.finish(), ["done"])
        self.assertEqual(ext.finish(), [])

    def test_finish_returns_nothing_for_invalid_trailing_text(self):
        ext = ActionLineExtractor()
        self.assertEqual(ext.feed("I cannot do that"), [])
        self.assertEqual(ext.finish(), [])

    def test_rejects_malformed_or_out_of_range_lines(self):
        ext = ActionLineExtractor()
        self.assertEqual(ext.feed("click 9999 1\nclick 57 4511\nclick 1\nhello\ndone\n"), ["done"])

    def test_accepts_common_model_artifacts(self):
        ext = ActionLineExtractor()
        text = "  `click 1 2`  \nNext action line: click 3 4\n- click 5 6\n"
        self.assertEqual(ext.feed(text), ["click 1 2", "click 3 4", "click 5 6"])

    def test_overlong_line_is_discarded_and_buffer_stays_bounded(self):
        ext = ActionLineExtractor()
        out = ext.feed("x" * 5000)
        self.assertEqual(out, [])
        self.assertLessEqual(ext.pending, ActionLineExtractor.MAX_LINE_CHARS)
        self.assertEqual(ext.feed("tail of junk\nclick 1 1\n"), ["click 1 1"])

    def test_tracks_raw_text_for_error_messages(self):
        ext = ActionLineExtractor()
        ext.feed("I think the icon is " + "x" * 500)
        self.assertIn("I think the icon is", ext.raw_text)
        self.assertLessEqual(len(ext.raw_text), 200)


class PromptTests(unittest.TestCase):
    def test_prompt_lists_open_app_action_and_rule(self):
        self.assertIn('open "<app name>"', SYSTEM_PROMPT)
        self.assertIn('open "Notes"', SYSTEM_PROMPT)


class ObservationTests(unittest.TestCase):
    def test_first_turn_includes_goal_state_and_elements(self):
        task = build_tasks()[0]
        obs = notes_observation()
        text = build_observation(task.goal, obs, first=True)
        lines = text.splitlines()
        self.assertEqual(lines[0], f"Goal: {task.goal}")
        self.assertTrue(lines[1].startswith("State: {"))
        state = json.loads(lines[1][len("State: "):])
        self.assertEqual(
            list(state.keys()),
            ["open_windows", "focused", "text_focus", "dark_mode", "notes_text", "notes_saved", "selected_file"],
        )
        nx, ny = ICONS["Notes"].norm_center()
        self.assertIn(f'- icon "Notes" -> click {nx} {ny}', lines)
        self.assertEqual(lines[-1], "Next action line:")

    def test_later_turn_omits_goal_and_lists_open_window_without_click(self):
        d = VirtualDesktop()
        nx, ny = ICONS["Notes"].norm_center()
        d.apply({"verb": "click", "nx": nx, "ny": ny})
        text = build_observation("whatever goal", d.snapshot(), first=False)
        self.assertNotIn("Goal:", text)
        self.assertIn('- window "Notes"', text)
        self.assertNotIn('window "Notes" -> click', text)
        self.assertIn('- button "Save" -> click', text)
        self.assertIn('- text_area "editor" -> click', text)

    def test_state_reflects_changes(self):
        d = VirtualDesktop()
        sx, sy = ICONS["Settings"].norm_center()
        d.apply({"verb": "click", "nx": sx, "ny": sy})
        d.apply({"verb": "click", "nx": 250, "ny": 222})
        text = build_observation("goal", d.snapshot(), first=False)
        state = json.loads(text.splitlines()[0][len("State: "):])
        self.assertTrue(state["dark_mode"])
        self.assertEqual(state["open_windows"], ["settings"])
        self.assertEqual(state["focused"], "settings")


class OllamaActorTests(unittest.TestCase):
    def setUp(self):
        self.tasks = build_tasks()
        self.task = self.tasks[0]
        self.obs = notes_observation()

    def actor(self, responses, **kwargs) -> OllamaActor:
        self.client = FakeOllamaClient(responses)
        kwargs.setdefault("tasks", self.tasks)
        return OllamaActor(self.client, **kwargs)

    def test_metadata(self):
        actor = self.actor([])
        self.assertEqual(actor.model, "fake-l1")
        self.assertIn("ollama", actor.runtime)
        self.assertIn("http://stub:11434", actor.runtime)
        self.assertEqual(actor.tier, "A")

    def test_step_streams_line_and_sends_prompt(self):
        actor = self.actor([["click ", "57 91", "\n"]])
        episode = actor.begin(self.task.goal)
        lines = list(episode.next_action(self.obs))
        self.assertEqual(lines, ["click 57 91"])
        self.assertEqual(len(self.client.calls), 1)
        call = self.client.calls[0]
        self.assertEqual(call["messages"][0], {"role": "system", "content": SYSTEM_PROMPT})
        self.assertEqual(
            call["messages"][1],
            {"role": "user", "content": build_observation(self.task.goal, self.obs, first=True)},
        )
        self.assertEqual(call["options"], {"temperature": 0.0, "num_predict": 160})
        self.assertEqual(call["stop"], ["\n"])

    def test_second_step_appends_assistant_turn_and_fresh_observation(self):
        actor = self.actor(["click 57 91\n", "done\n"])
        episode = actor.begin(self.task.goal)
        self.assertEqual(list(episode.next_action(self.obs)), ["click 57 91"])
        self.assertEqual(list(episode.next_action(self.obs)), ["done"])
        self.assertEqual(len(self.client.calls), 2)
        msgs = self.client.calls[1]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertEqual(msgs[2]["content"], "click 57 91")
        self.assertNotIn("Goal:", msgs[3]["content"])
        self.assertIn("State: ", msgs[3]["content"])

    def test_stops_reading_after_first_valid_line_and_closes_stream(self):
        actor = self.actor([["click 57 91\n", "click 1 1\n"]])
        episode = actor.begin(self.task.goal)
        self.assertEqual(list(episode.next_action(self.obs)), ["click 57 91"])
        self.assertEqual(self.client.yielded, 1)
        self.assertEqual(self.client.closed, 1)

    def test_retries_once_on_invalid_output_and_keeps_clean_trace(self):
        actor = self.actor(["I would click the Notes icon.", "click 57 91\n", "click 382 412\n"])
        episode = actor.begin(self.task.goal)
        self.assertEqual(list(episode.next_action(self.obs)), ["click 57 91"])
        self.assertEqual(len(self.client.calls), 2)
        first, retry = self.client.calls
        self.assertEqual(retry["messages"][: len(first["messages"])], first["messages"])
        extra = retry["messages"][len(first["messages"]):]
        self.assertEqual([m["role"] for m in extra], ["user"])
        self.assertIn("valid action line", extra[0]["content"])

        self.assertEqual(list(episode.next_action(self.obs)), ["click 382 412"])
        msgs = self.client.calls[2]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertEqual(msgs[2]["content"], "click 57 91")

    def test_raises_actor_error_after_retries_exhausted(self):
        actor = self.actor(["no action here", "still nothing"])
        episode = actor.begin(self.task.goal)
        with self.assertRaises(ActorError) as ctx:
            list(episode.next_action(self.obs))
        self.assertEqual(len(self.client.calls), 2)
        self.assertIn("no valid action line", str(ctx.exception))
        self.assertIn("still nothing", str(ctx.exception))

    def test_max_retries_zero_fails_on_first_invalid_output(self):
        actor = self.actor(["junk"], max_retries=0)
        episode = actor.begin(self.task.goal)
        with self.assertRaises(ActorError):
            list(episode.next_action(self.obs))
        self.assertEqual(len(self.client.calls), 1)

    def test_propagates_ollama_error_without_retry(self):
        actor = self.actor([OllamaError("could not reach Ollama at http://stub:11434")])
        episode = actor.begin(self.task.goal)
        with self.assertRaises(OllamaError):
            list(episode.next_action(self.obs))
        self.assertEqual(len(self.client.calls), 1)

    def test_done_line_is_yielded(self):
        actor = self.actor(["done"])
        episode = actor.begin(self.task.goal)
        self.assertEqual(list(episode.next_action(self.obs)), ["done"])

    def test_known_task_matches_goal_and_id(self):
        actor = self.actor([])
        self.assertEqual(actor.known_task(self.task.goal), self.task)
        self.assertEqual(actor.known_task(f"  {self.task.id}  "), self.task)
        self.assertIsNone(actor.known_task("make me a sandwich"))

    def test_invalid_constructor_arguments(self):
        with self.assertRaises(ValueError):
            OllamaActor(FakeOllamaClient([]), max_retries=-1)
        with self.assertRaises(ValueError):
            OllamaActor(FakeOllamaClient([]), num_predict=0)


if __name__ == "__main__":
    unittest.main()
