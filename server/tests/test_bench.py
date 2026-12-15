import unittest

from nebulaone_server.actor import OllamaActor
from nebulaone_server.bench import CLOCK_NAMES, format_report, percentile, run_bench
from nebulaone_server.virtual_desktop import Task, build_tasks


class FakeStreamClient:
    base_url = "http://stub:11434"
    model = "fake-l1"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def chat_stream(self, messages, *, options=None, stop=None):
        self.calls += 1
        item = self.responses.pop(0)
        chunks = [item] if isinstance(item, str) else list(item)
        for chunk in chunks:
            yield chunk


class PercentileTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(percentile([], 50), 0.0)

    def test_single(self):
        self.assertEqual(percentile([5.0], 95), 5.0)

    def test_nearest_rank(self):
        values = [float(i) for i in range(1, 11)]  # 1..10
        self.assertEqual(percentile(values, 50), 5.0)
        self.assertEqual(percentile(values, 95), 10.0)
        self.assertEqual(percentile(values, 10), 1.0)

    def test_unsorted_input(self):
        self.assertEqual(percentile([3.0, 1.0, 2.0], 50), 2.0)


class BenchTests(unittest.TestCase):
    def test_full_bench_passes(self):
        report = run_bench()
        self.assertTrue(report["all_passed"])
        self.assertEqual(report["model"], "scripted-v0")
        self.assertEqual(report["runtime"], "scripted (M0)")
        self.assertEqual(report["desktop"], "virtual-1440x900")
        self.assertEqual(
            [t["id"] for t in report["tasks"]],
            ["notes_hello", "toggle_dark", "files_select", "notes_and_dark", "dark_mode_roundtrip"],
        )
        self.assertEqual(report["steps"], 16)  # 4 + 2 + 2 + 5 + 3
        self.assertEqual([t["steps"] for t in report["tasks"]], [4, 2, 2, 5, 3])
        for task in report["tasks"]:
            self.assertTrue(task["success"])
            self.assertFalse(task["done"])
            self.assertIsNone(task["error"])
            self.assertGreater(task["wall_ms"], 0)

    def test_clocks_present_and_ordered(self):
        report = run_bench()
        self.assertEqual(tuple(report["clocks"].keys()), CLOCK_NAMES)
        for name in CLOCK_NAMES:
            clock = report["clocks"][name]
            if name == "observe":
                # every snapshot is timed, including the final check that ends a scripted episode
                expected_n = report["steps"] + len(report["tasks"])
            else:
                expected_n = report["steps"]
            self.assertEqual(clock["n"], expected_n, name)
            self.assertGreaterEqual(clock["p50"], 0)
            self.assertLessEqual(clock["p50"], clock["p95"])

    def test_step_latency_summary(self):
        report = run_bench()
        step = report["step"]
        self.assertEqual(step["n"], report["steps"])
        self.assertGreaterEqual(step["p50"], 0)
        self.assertLessEqual(step["p50"], step["p95"])
        # the full step must be at least as slow as its inference clock
        self.assertGreaterEqual(step["p50"], report["clocks"]["infer"]["p50"])

    def test_model_actor_streams_valid_dsl_and_passes(self):
        task = next(t for t in build_tasks() if t.id == "toggle_dark")
        client = FakeStreamClient(
            [["cli", "ck 57 211", "\n"], ["click 250 222\n"], ["done"]]
        )
        actor = OllamaActor(client, tasks=[task])
        report = run_bench(tasks=[task], actor=actor)
        self.assertTrue(report["all_passed"])
        self.assertEqual(report["model"], "fake-l1")
        self.assertIn("ollama", report["runtime"])
        self.assertEqual(report["steps"], 3)
        self.assertEqual(report["tasks"][0]["steps"], 3)
        self.assertTrue(report["tasks"][0]["done"])
        self.assertIsNone(report["tasks"][0]["error"])
        self.assertEqual(client.calls, 3)

    def test_model_actor_failure_is_reported_per_task(self):
        tasks = build_tasks()[:2]
        # first task: invalid output twice (one corrective retry) -> ActorError; second: fails too
        client = FakeStreamClient(["nonsense", "still nonsense", "junk", "junk"])
        actor = OllamaActor(client, tasks=tasks)
        report = run_bench(tasks=tasks, actor=actor)
        self.assertFalse(report["all_passed"])
        self.assertEqual(len(report["tasks"]), 2)
        for task_report in report["tasks"]:
            self.assertFalse(task_report["success"])
            self.assertFalse(task_report["done"])
            self.assertIn("no valid action line", task_report["error"])

    def test_step_limit_marks_task_failed(self):
        task = next(t for t in build_tasks() if t.id == "toggle_dark")
        client = FakeStreamClient(["click 57 211\n"] * 30)
        actor = OllamaActor(client, tasks=[task], max_retries=0)
        report = run_bench(tasks=[task], actor=actor, max_steps=3)
        self.assertFalse(report["all_passed"])
        self.assertEqual(report["steps"], 3)
        self.assertIsNotNone(report["tasks"][0]["error"])
        self.assertIn("step limit", report["tasks"][0]["error"])

    def test_failing_task_reported(self):
        bad = Task(id="bad_task", goal="Always fails", script=("click 500 500",), verify=lambda d: False)
        report = run_bench(tasks=[bad])
        self.assertFalse(report["all_passed"])
        self.assertEqual(report["steps"], 1)
        self.assertEqual(report["tasks"][0]["id"], "bad_task")
        self.assertFalse(report["tasks"][0]["success"])

    def test_deterministic_across_runs(self):
        first = run_bench()
        second = run_bench()
        self.assertEqual(
            [(t["id"], t["success"], t["steps"]) for t in first["tasks"]],
            [(t["id"], t["success"], t["steps"]) for t in second["tasks"]],
        )

    def test_format_report(self):
        text = format_report(run_bench())
        self.assertIn("ALL PASSED", text)
        self.assertIn("notes_hello", text)
        self.assertIn("Step latency", text)
        for name in CLOCK_NAMES:
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
