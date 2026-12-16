import unittest

from nebulaone_server.dsl import parse_action
from nebulaone_server.virtual_desktop import (
    DESKTOP_HEIGHT,
    DESKTOP_WIDTH,
    ICONS,
    ICON_TO_WINDOW,
    WINDOWS,
    VirtualDesktop,
    build_tasks,
)


def click_norm(desktop, nx, ny):
    return desktop.apply(parse_action(f"click {nx} {ny}"))


def run_script(desktop, script):
    for line in script:
        desktop.apply(parse_action(line))
    return desktop


class GeometryTests(unittest.TestCase):
    def test_norm_endpoints(self):
        d = VirtualDesktop()
        self.assertEqual(d.norm_to_px(0, 0), (0, 0))
        self.assertEqual(d.norm_to_px(1000, 1000), (DESKTOP_WIDTH - 1, DESKTOP_HEIGHT - 1))

    def test_norm_rejects_out_of_range(self):
        d = VirtualDesktop()
        for nx, ny in [(1001, 0), (-1, 0), (0, 1001), (0, -1)]:
            with self.subTest(nx=nx, ny=ny):
                with self.assertRaises(ValueError):
                    d.norm_to_px(nx, ny)

    def test_norm_center_roundtrip_lands_inside_rect(self):
        d = VirtualDesktop()
        rects = list(ICONS.values())
        for win in WINDOWS.values():
            rects.extend(button.rect for button in win.buttons.values())
            rects.extend(rect for _, rect in win.items)
            if win.text_area is not None:
                rects.append(win.text_area)
        for rect in rects:
            with self.subTest(rect=rect):
                nx, ny = rect.norm_center()
                px, py = d.norm_to_px(nx, ny)
                self.assertTrue(rect.contains(px, py), f"({px},{py}) not in {rect}")


class DesktopBehaviorTests(unittest.TestCase):
    def test_initial_snapshot(self):
        snap = VirtualDesktop().snapshot()
        self.assertEqual(snap["open_windows"], [])
        self.assertIsNone(snap["focused"])
        self.assertFalse(snap["dark_mode"])
        self.assertEqual(snap["notes_text"], "")
        icons = [el for el in snap["a11y"] if el["role"] == "icon"]
        self.assertEqual({el["name"] for el in icons}, set(ICONS))

    def test_every_icon_opens_its_window(self):
        for label, rect in ICONS.items():
            with self.subTest(icon=label):
                d = VirtualDesktop()
                nx, ny = rect.norm_center()
                entry = click_norm(d, nx, ny)
                self.assertEqual(entry["event"], f"open:{ICON_TO_WINDOW[label]}")
                self.assertEqual(d.open_windows, [ICON_TO_WINDOW[label]])
                self.assertEqual(d.focused, ICON_TO_WINDOW[label])

    def test_open_action_opens_named_app(self):
        for name, wid in [
            ("Notes", "notes"),
            ("notes", "notes"),
            ("Settings", "settings"),
            ("System Settings", "settings"),
            ("Finder", "files"),
        ]:
            with self.subTest(name=name):
                d = VirtualDesktop()
                entry = d.apply(parse_action(f'open "{name}"'))
                self.assertEqual(entry["event"], f"open:{wid}")
                self.assertEqual(d.open_windows, [wid])
                self.assertEqual(d.focused, wid)

    def test_open_action_unknown_app_is_a_noop(self):
        d = VirtualDesktop()
        entry = d.apply(parse_action('open "Calculator"'))
        self.assertEqual(entry["event"], "open-unknown:calculator")
        self.assertEqual(d.open_windows, [])
        self.assertIsNone(d.focused)

    def test_reopening_focuses_without_duplicate(self):
        d = VirtualDesktop()
        notes_n = ICONS["Notes"].norm_center()
        settings_n = ICONS["Settings"].norm_center()
        click_norm(d, *notes_n)
        click_norm(d, *notes_n)
        self.assertEqual(d.open_windows, ["notes"])
        click_norm(d, *settings_n)
        self.assertEqual(d.open_windows, ["notes", "settings"])
        self.assertEqual(d.focused, "settings")
        click_norm(d, *notes_n)
        self.assertEqual(d.open_windows, ["settings", "notes"])
        self.assertEqual(d.focused, "notes")

    def test_click_desktop_clears_focus(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Notes"].norm_center())
        entry = click_norm(d, 500, 30)
        self.assertEqual(entry["event"], "click:desktop")
        self.assertIsNone(d.focused)
        self.assertFalse(d.text_focus)

    def test_type_requires_text_focus(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Notes"].norm_center())
        entry = d.apply(parse_action('type "ignored"'))
        self.assertEqual(entry["event"], "typed-ignored")
        self.assertEqual(d.notes_text, "")
        click_norm(d, *WINDOWS["notes"].text_area.norm_center())
        self.assertTrue(d.text_focus)
        entry = d.apply(parse_action('type "Hello, Nebula"'))
        self.assertEqual(entry["event"], "typed")
        self.assertEqual(d.notes_text, "Hello, Nebula")
        save = click_norm(d, *WINDOWS["notes"].buttons["save"].rect.norm_center())
        self.assertEqual(save["event"], "clicked:save")
        self.assertTrue(d.notes_saved)

    def test_ctrl_s_saves_notes(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Notes"].norm_center())
        entry = d.apply(parse_action("key ctrl+s"))
        self.assertEqual(entry["event"], "notes-saved")
        self.assertTrue(d.notes_saved)
        self.assertEqual(d.last_key, "ctrl+s")

    def test_enter_inserts_newline_when_typing(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Notes"].norm_center())
        click_norm(d, *WINDOWS["notes"].text_area.norm_center())
        d.apply(parse_action('type "a"'))
        d.apply(parse_action("key enter"))
        d.apply(parse_action('type "b"'))
        self.assertEqual(d.notes_text, "a\nb")

    def test_toggle_dark_flips(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Settings"].norm_center())
        entry = click_norm(d, *WINDOWS["settings"].buttons["toggle_dark"].rect.norm_center())
        self.assertEqual(entry["event"], "clicked:toggle_dark")
        self.assertTrue(d.dark_mode)
        click_norm(d, *WINDOWS["settings"].buttons["toggle_dark"].rect.norm_center())
        self.assertFalse(d.dark_mode)

    def test_files_selection(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Files"].norm_center())
        click_norm(d, *WINDOWS["files"].items[1][1].norm_center())
        self.assertEqual(d.selected_file, "budget.csv")
        click_norm(d, *WINDOWS["files"].items[0][1].norm_center())
        self.assertEqual(d.selected_file, "report.txt")

    def test_misc_actions_logged(self):
        d = VirtualDesktop()
        d.apply(parse_action("move 100 200"))
        self.assertEqual(d.cursor, d.norm_to_px(100, 200))
        d.apply(parse_action("scroll down 3"))
        d.apply(parse_action("wait 10"))
        d.apply(parse_action("done"))
        self.assertEqual([e["event"] for e in d.log], ["move", "scroll:down:3", "wait", "done"])

    def test_unsupported_verb_raises(self):
        with self.assertRaises(ValueError):
            VirtualDesktop().apply({"verb": "screenshot"})

    def test_snapshot_includes_open_window_controls(self):
        d = VirtualDesktop()
        click_norm(d, *ICONS["Notes"].norm_center())
        snap = d.snapshot()
        roles = {(el["role"], el["name"]) for el in snap["a11y"]}
        self.assertIn(("window", "Notes"), roles)
        self.assertIn(("button", "Save"), roles)
        self.assertIn(("text_area", "editor"), roles)


class TaskTests(unittest.TestCase):
    def test_task_table(self):
        tasks = build_tasks()
        self.assertEqual(
            [t.id for t in tasks],
            ["notes_hello", "toggle_dark", "files_select", "notes_and_dark", "dark_mode_roundtrip"],
        )
        self.assertEqual(len({t.goal for t in tasks}), len(tasks))
        for task in tasks:
            self.assertTrue(task.script)
            for line in task.script:
                parse_action(line)  # must parse cleanly

    def test_every_task_verifies_after_its_script(self):
        for task in build_tasks():
            with self.subTest(task=task.id):
                fresh = VirtualDesktop()
                self.assertFalse(task.verify(fresh), "must not pass before any action")
                run_script(fresh, task.script)
                self.assertTrue(task.verify(fresh))

    def test_files_select_fails_for_wrong_file(self):
        task = next(t for t in build_tasks() if t.id == "files_select")
        d = VirtualDesktop()
        click_norm(d, *ICONS["Files"].norm_center())
        click_norm(d, *WINDOWS["files"].items[1][1].norm_center())
        self.assertFalse(task.verify(d))

    def test_dark_mode_roundtrip_requires_two_toggles(self):
        task = next(t for t in build_tasks() if t.id == "dark_mode_roundtrip")
        d = VirtualDesktop()
        click_norm(d, *ICONS["Settings"].norm_center())
        click_norm(d, *WINDOWS["settings"].buttons["toggle_dark"].rect.norm_center())
        self.assertTrue(d.dark_mode)
        self.assertFalse(task.verify(d), "no toggle at all is not the same as on-then-off")
        click_norm(d, *WINDOWS["settings"].buttons["toggle_dark"].rect.norm_center())
        self.assertFalse(d.dark_mode)
        self.assertTrue(task.verify(d))

    def test_notes_and_dark_requires_both_apps(self):
        task = next(t for t in build_tasks() if t.id == "notes_and_dark")
        d = VirtualDesktop()
        click_norm(d, *ICONS["Notes"].norm_center())
        click_norm(d, *WINDOWS["notes"].text_area.norm_center())
        d.apply(parse_action('type "Report ready"'))
        self.assertFalse(task.verify(d), "notes alone must not verify")
        click_norm(d, *ICONS["Settings"].norm_center())
        self.assertFalse(task.verify(d), "settings open alone must not verify")
        click_norm(d, *WINDOWS["settings"].buttons["toggle_dark"].rect.norm_center())
        self.assertTrue(task.verify(d))
        # wrong or incomplete note text must fail even with dark mode on
        d2 = VirtualDesktop()
        click_norm(d2, *ICONS["Settings"].norm_center())
        click_norm(d2, *WINDOWS["settings"].buttons["toggle_dark"].rect.norm_center())
        self.assertFalse(task.verify(d2))


if __name__ == "__main__":
    unittest.main()
