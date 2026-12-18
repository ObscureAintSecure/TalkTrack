"""AI results go to the recording that asked for them (#88)."""
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

A = {"directory": "D:/rec/a"}
B = {"directory": "D:/rec/b"}


def _window(current, worker_session):
    stub = MagicMock()
    stub._current_session = current
    stub._summarize_worker.session = worker_session
    stub._is_current_session.side_effect = lambda s: s is None or s is current
    return stub


class TestSummaryGoesToItsRecording(unittest.TestCase):

    def test_same_recording_shows_and_saves(self):
        from app.main_window import MainWindow
        stub = _window(A, A)
        with patch("app.main_window.atomic_write_text") as write:
            MainWindow._on_summary_ready(stub, "sum")
        stub.summary_panel.set_summary.assert_called_once_with("sum")
        write.assert_called_once_with(Path("D:/rec/a") / "summary.md", "sum")

    def test_after_switching_saves_to_the_original_and_leaves_the_panel(self):
        from app.main_window import MainWindow
        stub = _window(B, A)
        with patch("app.main_window.atomic_write_text") as write:
            MainWindow._on_summary_ready(stub, "sum")
        stub.summary_panel.set_summary.assert_not_called()
        write.assert_called_once_with(Path("D:/rec/a") / "summary.md", "sum")

    def test_action_items_after_switching(self):
        from app.main_window import MainWindow
        stub = _window(B, A)
        MainWindow._on_actions_ready(stub, [{"task": "x"}])
        stub.action_items_panel.set_items.assert_not_called()
        stub._save_action_items.assert_called_once_with([{"task": "x"}], A)

    def test_action_items_same_recording(self):
        from app.main_window import MainWindow
        stub = _window(A, A)
        MainWindow._on_actions_ready(stub, [{"task": "x"}])
        stub.action_items_panel.set_items.assert_called_once_with([{"task": "x"}])
        stub._save_action_items.assert_called_once_with([{"task": "x"}], A)

    def test_save_action_items_writes_to_the_given_recording(self):
        from app.main_window import MainWindow
        stub = _window(B, A)
        with patch("app.main_window.atomic_write_json") as write:
            MainWindow._save_action_items(stub, [1], A)
        self.assertEqual(write.call_args[0][0], Path("D:/rec/a") / "action_items.json")

    def test_edited_action_items_save_to_the_shown_recording(self):
        from app.main_window import MainWindow
        stub = _window(B, A)
        MainWindow._on_action_items_changed(stub, [1])
        stub._save_action_items.assert_called_once_with([1], B)

    def test_error_after_switching_leaves_the_panels(self):
        from app.main_window import MainWindow
        stub = _window(B, A)
        MainWindow._on_summarize_error(stub, "boom")
        stub.summary_panel.set_error.assert_not_called()
        stub.action_items_panel.set_error.assert_not_called()

    def test_error_same_recording_restores_the_panels(self):
        from app.main_window import MainWindow
        stub = _window(A, A)
        MainWindow._on_summarize_error(stub, "boom")
        stub.summary_panel.set_error.assert_called_once()
        stub.action_items_panel.set_error.assert_called_once()


def _panel(session_dir, history):
    stub = MagicMock()
    stub._session_dir = session_dir
    stub._history = history
    return stub


def _worker(session_dir, history):
    worker = MagicMock()
    worker.session_dir = session_dir
    worker.history = history
    return worker


class TestChatAnswerGoesToItsRecording(unittest.TestCase):

    def test_same_recording_shows_and_saves(self):
        from app.ui.chat_panel import ChatPanel
        stub = _panel("D:/rec/a", [])
        ChatPanel._on_response(stub, "answer", _worker("D:/rec/a", []))
        stub._add_message.assert_called_once_with("assistant", "answer")
        stub._save_history.assert_called_once_with()

    def test_after_switching_saves_to_the_original_only(self):
        from app.ui import chat_panel
        question = [{"role": "user", "content": "q"}]
        stub = _panel("D:/rec/b", [])
        stub._save_answer_for = chat_panel.ChatPanel._save_answer_for
        with patch.object(chat_panel, "atomic_write_json") as write:
            chat_panel.ChatPanel._on_response(stub, "answer", _worker("D:/rec/a", question))
        stub._add_message.assert_not_called()
        stub._save_history.assert_not_called()
        path, saved = write.call_args[0][:2]
        self.assertEqual(path, Path("D:/rec/a") / "chat_history.json")
        self.assertEqual(saved, question + [{"role": "assistant", "content": "answer"}])

    def test_error_after_switching_is_not_shown(self):
        from app.ui.chat_panel import ChatPanel
        stub = _panel("D:/rec/b", [])
        ChatPanel._on_error(stub, "boom", _worker("D:/rec/a", []))
        stub._add_message.assert_not_called()

    def test_send_binds_the_worker_to_the_recording(self):
        from app.ui import chat_panel
        stub = _panel("D:/rec/a", [{"role": "user", "content": "q"}])
        stub._input.text.return_value = "q"
        stub._provider_available = True
        with patch.object(chat_panel, "ChatWorker") as cls:
            chat_panel.ChatPanel._send_message(stub)
        worker = cls.return_value
        self.assertEqual(worker.session_dir, "D:/rec/a")
        self.assertEqual(worker.history, stub._history)
        self.assertIsNot(worker.history, stub._history)  # a snapshot


if __name__ == "__main__":
    unittest.main()
