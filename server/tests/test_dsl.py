import unittest

from nebulaone_server.dsl import ActionSyntaxError, parse_action


class ParseOkTests(unittest.TestCase):
    def test_valid_lines(self):
        cases = [
            ("click 76 124", {"verb": "click", "nx": 76, "ny": 124}),
            ("click 0 0", {"verb": "click", "nx": 0, "ny": 0}),
            ("click 1000 1000", {"verb": "click", "nx": 1000, "ny": 1000}),
            ("click  76   124", {"verb": "click", "nx": 76, "ny": 124}),
            ("dblclick 500 500", {"verb": "dblclick", "nx": 500, "ny": 500}),
            ("move 10 999", {"verb": "move", "nx": 10, "ny": 999}),
            ("scroll down 3", {"verb": "scroll", "direction": "down", "count": 3}),
            ("scroll up 1", {"verb": "scroll", "direction": "up", "count": 1}),
            ('type "Hello, Nebula"', {"verb": "type", "text": "Hello, Nebula"}),
            ('type "say \\"hi\\""', {"verb": "type", "text": 'say "hi"'}),
            ('type "caf\\u00e9"', {"verb": "type", "text": "café"}),
            ('open "Notes"', {"verb": "open", "name": "Notes"}),
            ('open "Visual Studio Code"', {"verb": "open", "name": "Visual Studio Code"}),
            ('open "  TextEdit  "', {"verb": "open", "name": "TextEdit"}),
            ("key ctrl+s", {"verb": "key", "combo": "ctrl+s"}),
            ("key enter", {"verb": "key", "combo": "enter"}),
            ("wait 300", {"verb": "wait", "ms": 300}),
            ("wait 0", {"verb": "wait", "ms": 0}),
            ("done", {"verb": "done"}),
            ("  click 1 2  ", {"verb": "click", "nx": 1, "ny": 2}),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(parse_action(line), expected)

    def test_type_with_unicode(self):
        self.assertEqual(parse_action('type "héllo 世界"')["text"], "héllo 世界")


class ParseErrorTests(unittest.TestCase):
    def test_invalid_lines(self):
        bad = [
            "",
            "   ",
            "click",
            "click 1",
            "click 1 2 3",
            "click 1001 0",
            "click -1 0",
            "click a b",
            "click 1.5 2",
            "move 1001 500",
            "scroll down",
            "scroll down 0",
            "scroll down 101",
            "scroll sideways 2",
            "scroll down many",
            "type",
            "type Hello",
            'type "unterminated',
            'type "bad \\q escape"',
            "type 123",
            "open",
            "open Notes",
            'open "unterminated',
            'open ""',
            'open "   "',
            "open 123",
            'open "bad \\q escape"',
            "key",
            "key ctrl+",
            "key ctrl + s",
            "wait",
            "wait -5",
            "wait 60001",
            "wait soon",
            "done now",
            "screenshot",
            "CLICK 1 2",
        ]
        for line in bad:
            with self.subTest(line=line):
                with self.assertRaises(ActionSyntaxError):
                    parse_action(line)

    def test_non_string(self):
        with self.assertRaises(ActionSyntaxError):
            parse_action(None)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
