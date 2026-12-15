import unittest

from nebulaone_server.engine import ScriptedActor, UnknownGoalError
from nebulaone_server.virtual_desktop import build_tasks


class ScriptedActorEpisodeTests(unittest.TestCase):
    def setUp(self):
        self.tasks = build_tasks()
        self.actor = ScriptedActor(self.tasks)
        self.task = self.tasks[0]

    def test_metadata(self):
        self.assertEqual(self.actor.model, "scripted-v0")
        self.assertEqual(self.actor.runtime, "scripted (M0)")
        self.assertEqual(self.actor.tier, "A")

    def test_begin_yields_script_lines_one_per_observation(self):
        episode = self.actor.begin(self.task.goal)
        observation = {"irrelevant": True}
        for expected in self.task.script:
            lines = list(episode.next_action(observation))
            self.assertEqual(lines, [expected])
        self.assertEqual(list(episode.next_action(observation)), [])

    def test_begin_accepts_task_id_and_rejects_unknown(self):
        episode = self.actor.begin(self.task.id)
        self.assertEqual(list(episode.next_action({})), [self.task.script[0]])
        with self.assertRaises(UnknownGoalError):
            self.actor.begin("make me a sandwich")

    def test_known_task_returns_none_for_unknown(self):
        self.assertEqual(self.actor.known_task(self.task.goal), self.task)
        self.assertEqual(self.actor.known_task(self.task.id), self.task)
        self.assertIsNone(self.actor.known_task("definitely unknown"))

    def test_resolve_and_plan_remain_available(self):
        self.assertEqual(self.actor.resolve(self.task.id), self.task)
        self.assertEqual(self.actor.plan(self.task.goal), list(self.task.script))


if __name__ == "__main__":
    unittest.main()
