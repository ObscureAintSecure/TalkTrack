"""The "What's new" dialog: which notes show, and when (#169)."""
import unittest
from unittest.mock import MagicMock, patch

from app import whats_new
from app.whats_new import (
    ENTRIES, highlighted_id, latest_id, split_visible, startup_plan,
)
from app.main_window import MainWindow
from app.recording.recorder import RecordingState


def _entries(*ids, highlight=()):
    return [{"id": i, "title": f"t{i}", "body": f"b{i}", "highlight": i in highlight}
            for i in ids]


class TestShippedEntries(unittest.TestCase):
    def test_ids_are_unique_positive_integers(self):
        ids = [e["id"] for e in ENTRIES]
        self.assertTrue(all(isinstance(i, int) and i > 0 for i in ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_entry_has_a_title_and_a_body(self):
        for entry in ENTRIES:
            self.assertTrue(entry["title"].strip())
            self.assertTrue(entry["body"].strip())

    def test_actions_open_a_settings_tab_that_exists(self):
        for entry in ENTRIES:
            action = entry.get("action")
            if action is not None:
                kind, _, tab = action.partition(":")
                self.assertEqual(kind, "settings")
                self.assertIn(tab, whats_new.SETTINGS_TABS)
                self.assertTrue(entry.get("action_label"))


def _version_key(text):
    return tuple(int(part) for part in text.split("."))


class TestVersions(unittest.TestCase):
    """One app version, and every note says which version it shipped in (#170)."""

    def test_pyproject_and_lock_match_the_app_version(self):
        import re
        from pathlib import Path
        from app.version import __version__
        root = Path(__file__).resolve().parent.parent
        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'\nversion = "{__version__}"\n', pyproject)
        lock = (root / "uv.lock").read_text(encoding="utf-8")
        found = re.search(r'name = "talktrack"\r?\nversion = "([^"]+)"', lock)
        self.assertEqual(found.group(1), __version__)

    def test_about_dialog_shows_the_app_version(self):
        from app.ui import about_dialog
        from app.version import __version__
        self.assertEqual(about_dialog.VERSION, __version__)

    def test_every_entry_has_a_version(self):
        for entry in ENTRIES:
            self.assertRegex(entry["version"], r"^\d+\.\d+\.\d+$")

    def test_newest_entry_is_on_the_current_version(self):
        from app.version import __version__
        newest = max(ENTRIES, key=lambda e: e["id"])
        self.assertEqual(newest["version"], __version__)

    def test_a_newer_entry_never_has_an_older_version(self):
        ordered = sorted(ENTRIES, key=lambda e: e["id"])
        keys = [_version_key(e["version"]) for e in ordered]
        self.assertEqual(keys, sorted(keys))

    def test_by_version_groups_neighbours(self):
        entries = [
            {"id": 4, "version": "1.2.0"},
            {"id": 3, "version": "1.1.0"},
            {"id": 2, "version": "1.1.0"},
            {"id": 1},
        ]
        groups = whats_new.by_version(entries)
        self.assertEqual([(v, [e["id"] for e in es]) for v, es in groups],
                         [("1.2.0", [4]), ("1.1.0", [3, 2]), (None, [1])])

    def test_by_version_of_nothing(self):
        self.assertEqual(whats_new.by_version([]), [])


class TestStartupPlan(unittest.TestCase):
    def test_fresh_install_sees_nothing_and_is_caught_up(self):
        self.assertEqual(startup_plan(_entries(1, 2), seen=None, fresh=True), ([], 2))

    def test_existing_user_without_a_record_sees_everything(self):
        shown, seen = startup_plan(_entries(1, 2), seen=None, fresh=False)
        self.assertEqual([e["id"] for e in shown], [2, 1])
        self.assertEqual(seen, 2)

    def test_only_entries_after_the_last_seen_newest_first(self):
        shown, seen = startup_plan(_entries(1, 3, 2, 4), seen=2, fresh=False)
        self.assertEqual([e["id"] for e in shown], [4, 3])
        self.assertEqual(seen, 4)

    def test_caught_up_shows_nothing(self):
        self.assertEqual(startup_plan(_entries(1, 2), seen=2, fresh=False), ([], 2))

    def test_turned_off_shows_nothing_but_catches_up(self):
        self.assertEqual(
            startup_plan(_entries(1, 2), seen=0, fresh=False, enabled=False), ([], 2))

    def test_seen_never_goes_backwards(self):
        self.assertEqual(startup_plan(_entries(1), seen=7, fresh=False), ([], 7))

    def test_garbage_in_the_setting_counts_as_never_seen(self):
        shown, _ = startup_plan(_entries(1), seen="oops", fresh=False)
        self.assertEqual(len(shown), 1)

    def test_no_entries(self):
        self.assertEqual(startup_plan([], seen=None, fresh=False), ([], 0))
        self.assertEqual(latest_id([]), 0)


class TestSplitVisible(unittest.TestCase):
    def test_short_list_is_shown_whole(self):
        shown, earlier = split_visible(_entries(3, 2, 1), cap=5)
        self.assertEqual((len(shown), earlier), (3, 0))

    def test_long_list_is_capped(self):
        shown, earlier = split_visible(_entries(7, 6, 5, 4, 3, 2, 1), cap=5)
        self.assertEqual([e["id"] for e in shown], [7, 6, 5, 4, 3])
        self.assertEqual(earlier, 2)

    def test_no_cap(self):
        shown, earlier = split_visible(_entries(3, 2, 1), cap=None)
        self.assertEqual((len(shown), earlier), (3, 0))


class TestHighlight(unittest.TestCase):
    def test_only_the_newest_highlighted_entry(self):
        self.assertEqual(highlighted_id(_entries(4, 3, 2, highlight=(3, 2))), 3)

    def test_none(self):
        self.assertIsNone(highlighted_id(_entries(2, 1)))


def _window(seen=1, enabled=True, fresh=False):
    values = {("general", "whats_new_seen"): seen, ("general", "whats_new_show"): enabled}
    stub = MagicMock()
    stub.config.get.side_effect = lambda *keys: values[keys]
    stub.config.fresh_install = fresh
    stub._closing = False
    stub._startup_checks_done = True
    stub._whats_new_waits = 0
    stub.recorder.state = RecordingState.IDLE
    stub._is_hidden_to_tray.return_value = False
    return stub


class TestMainWindowStartup(unittest.TestCase):
    def setUp(self):
        for target, value in (
            ("app.main_window.whats_new.ENTRIES", _entries(1, 2, 3)),
            ("app.main_window.QApplication.activeModalWidget", MagicMock(return_value=None)),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("app.main_window.QTimer")
        self.timer = patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, stub):
        MainWindow._maybe_show_whats_new(stub)

    def test_shows_the_unseen_entries(self):
        stub = _window(seen=1)
        self._run(stub)
        (entries,), kwargs = stub._run_whats_new_dialog.call_args
        self.assertEqual([e["id"] for e in entries], [3, 2])
        self.assertTrue(kwargs["startup"])

    def test_nothing_new_shows_nothing(self):
        stub = _window(seen=3)
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        stub.config.set.assert_not_called()

    def test_fresh_install_is_caught_up_silently(self):
        stub = _window(seen=None, fresh=True)
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        stub.config.set.assert_called_once_with("general", "whats_new_seen", 3)

    def test_turned_off_is_caught_up_silently(self):
        stub = _window(seen=1, enabled=False)
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        stub.config.set.assert_called_once_with("general", "whats_new_seen", 3)

    def test_waits_for_the_other_startup_dialogs(self):
        stub = _window(seen=1)
        stub._startup_checks_done = False
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        stub.config.set.assert_not_called()
        self.timer.singleShot.assert_called_once()

    def test_waits_while_another_dialog_is_open(self):
        stub = _window(seen=1)
        with patch("app.main_window.QApplication.activeModalWidget",
                   return_value=MagicMock()):
            self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        self.timer.singleShot.assert_called_once()

    def test_stops_waiting_for_the_checks_eventually(self):
        stub = _window(seen=1)
        stub._startup_checks_done = False
        stub._whats_new_waits = 1000
        self._run(stub)
        stub._run_whats_new_dialog.assert_called_once()

    def test_left_for_next_start_while_recording(self):
        stub = _window(seen=1)
        stub.recorder.state = RecordingState.RECORDING
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        stub.config.set.assert_not_called()
        self.timer.singleShot.assert_not_called()

    def test_left_for_next_start_while_hidden_to_tray(self):
        stub = _window(seen=1)
        stub._is_hidden_to_tray.return_value = True
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()
        stub.config.set.assert_not_called()

    def test_nothing_while_closing(self):
        stub = _window(seen=1)
        stub._closing = True
        self._run(stub)
        stub._run_whats_new_dialog.assert_not_called()


class TestMainWindowDialogResult(unittest.TestCase):
    def _run(self, stub, dialog, startup=True):
        with patch("app.main_window.WhatsNewDialog", return_value=dialog), \
                patch("app.main_window.whats_new.ENTRIES", _entries(1, 2, 3)):
            MainWindow._run_whats_new_dialog(stub, _entries(3, 2), startup=startup)

    def _dialog(self, action=None, show=True):
        dialog = MagicMock()
        dialog.action = action
        dialog.show_after_updates.return_value = show
        return dialog

    def test_closing_it_marks_everything_seen(self):
        stub = _window(seen=1)
        self._run(stub, self._dialog())
        stub.config.set.assert_any_call("general", "whats_new_seen", 3)
        stub._open_settings.assert_not_called()

    def test_unticking_the_box_is_saved(self):
        stub = _window(seen=1)
        self._run(stub, self._dialog(show=False))
        stub.config.set.assert_any_call("general", "whats_new_show", False)

    def test_action_opens_the_settings_tab(self):
        stub = _window(seen=1)
        self._run(stub, self._dialog(action="settings:general"))
        stub._open_settings.assert_called_once_with(tab="general")

    def test_from_the_menu_nothing_is_marked_seen(self):
        stub = _window(seen=1)
        self._run(stub, self._dialog(), startup=False)
        for call in stub.config.set.call_args_list:
            self.assertNotEqual(call.args[:2], ("general", "whats_new_seen"))


if __name__ == "__main__":
    unittest.main()
