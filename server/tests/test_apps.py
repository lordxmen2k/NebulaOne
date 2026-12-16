import unittest

from nebulaone_server.apps import detect_app_to_open


class DetectAppTests(unittest.TestCase):
    def test_open_use_and_in_phrasings(self):
        cases = [
            ("Open Notes, type a poem and save.", "Notes"),
            ("use notes to write a note to Elena that I will be late on Tuesday", "Notes"),
            ("type a poem in TextEdit", "TextEdit"),
            ("Open the Notes app and write hi", "Notes"),
            ("Open TextEdit and type a poem.", "TextEdit"),
            ("Open System Settings", "System Settings"),
            ("Open Settings and turn on dark mode.", "System Settings"),
            ("Open Files and select report.txt.", "Finder"),
            ("open Safari and search for the weather", "Safari"),
            ("using Google Chrome open example.com", "Google Chrome"),
            ("Launch Calculator", "Calculator"),
        ]
        for goal, expected in cases:
            with self.subTest(goal=goal):
                self.assertEqual(detect_app_to_open(goal), expected)

    def test_goals_without_app(self):
        for goal in [
            "Type a poem into the focused document.",
            "Type a note for my accountant Elena that I will be late for the meeting on Tuesday",
            "Type a note in the focused document.",
            "click the button",
            "do the thing",
            "",
        ]:
            with self.subTest(goal=goal):
                self.assertIsNone(detect_app_to_open(goal))

    def test_non_string(self):
        self.assertIsNone(detect_app_to_open(None))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
