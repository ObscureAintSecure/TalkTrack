"""Opening a recording: no AI SDK on the UI thread, and a visible loading state (#164)."""
import unittest
from unittest.mock import MagicMock, patch


class TestProviderConfigured(unittest.TestCase):

    def _check(self, config):
        from app.ai.provider_factory import provider_configured
        return provider_configured(config)

    def test_none_or_missing(self):
        self.assertFalse(self._check({}))
        self.assertFalse(self._check({"provider": "none"}))

    def test_cloud_needs_an_api_key(self):
        self.assertTrue(self._check({"provider": "claude", "api_key": "k"}))
        self.assertFalse(self._check({"provider": "claude"}))
        self.assertFalse(self._check({"provider": "claude", "api_key": ""}))

    def test_local_needs_no_key(self):
        self.assertTrue(self._check({"provider": "local"}))


class TestChatWorkerCreatesProviderInItsThread(unittest.TestCase):

    def test_run_asks_for_the_provider_and_uses_it(self):
        from app.ui.chat_panel import ChatWorker
        stub = MagicMock()
        provider = stub._get_provider.return_value
        provider.complete.return_value = "answer"
        stub._context, stub._prompt = "ctx", "q"

        ChatWorker.run(stub)

        provider.complete.assert_called_once_with("q", "ctx")
        stub.response_ready.emit.assert_called_once_with("answer")

    def test_run_reports_a_provider_that_cannot_be_created(self):
        from app.ui.chat_panel import ChatWorker
        stub = MagicMock()
        stub._get_provider.side_effect = KeyError("api_key")
        ChatWorker.run(stub)
        stub.error.emit.assert_called_once()
        stub.response_ready.emit.assert_not_called()

    def test_run_reports_no_provider(self):
        from app.ui.chat_panel import ChatWorker
        stub = MagicMock()
        stub._get_provider.return_value = None
        ChatWorker.run(stub)
        stub.error.emit.assert_called_once()


class TestChatPanelSend(unittest.TestCase):

    def _stub(self, available):
        stub = MagicMock()
        stub._input.text.return_value = "question"
        stub._provider_available = available
        stub._history = []
        return stub

    def test_send_hands_the_getter_to_the_worker(self):
        from app.ui import chat_panel
        stub = self._stub(True)
        with patch.object(chat_panel, "ChatWorker") as worker:
            chat_panel.ChatPanel._send_message(stub)
        self.assertIs(worker.call_args[0][0], stub._get_provider)
        stub._get_provider.assert_not_called()  # created in the worker, not here

    def test_send_does_nothing_without_a_configured_provider(self):
        from app.ui import chat_panel
        stub = self._stub(False)
        with patch.object(chat_panel, "ChatWorker") as worker:
            chat_panel.ChatPanel._send_message(stub)
        worker.assert_not_called()


class TestMainWindowChatProvider(unittest.TestCase):

    def _stub(self, ai):
        stub = MagicMock()
        stub.config.data = {"ai": ai}
        stub._chat_provider_cache = None
        return stub

    def test_created_once_while_settings_are_unchanged(self):
        from app.main_window import MainWindow
        stub = self._stub({"provider": "claude", "api_key": "k"})
        with patch("app.ai.provider_factory.create_provider") as create:
            first = MainWindow._chat_provider(stub)
            second = MainWindow._chat_provider(stub)
        create.assert_called_once_with({"provider": "claude", "api_key": "k"})
        self.assertIs(first, second)

    def test_recreated_when_ai_settings_change(self):
        from app.main_window import MainWindow
        stub = self._stub({"provider": "claude", "api_key": "k"})
        with patch("app.ai.provider_factory.create_provider") as create:
            MainWindow._chat_provider(stub)
            stub.config.data["ai"]["api_key"] = "other"
            MainWindow._chat_provider(stub)
        self.assertEqual(create.call_count, 2)

    def test_chat_context_update_creates_no_provider(self):
        from app.main_window import MainWindow
        stub = self._stub({"provider": "claude", "api_key": "k"})
        stub._transcript = None
        stub._current_session = None
        with patch("app.ai.provider_factory.create_provider") as create:
            MainWindow._update_chat_context(stub)
        create.assert_not_called()
        stub.chat_panel.set_provider_source.assert_called_once_with(
            stub._chat_provider, True
        )

    def test_selecting_a_recording_creates_no_provider(self):
        from app.main_window import MainWindow
        stub = self._stub({"provider": "claude", "api_key": "k"})
        stub._is_current_session.return_value = False
        with patch("app.main_window.Path") as path, \
                patch("app.ai.provider_factory.create_provider") as create:
            path.return_value.__truediv__.return_value.exists.return_value = False
            MainWindow._on_recording_selected(stub, {"directory": "D:/rec/a", "audio_files": {}})
        create.assert_not_called()


class TestLoadingState(unittest.TestCase):

    def test_begin_shows_name_and_busy_cursor(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        MainWindow._begin_recording_load(stub, {"directory": "D:/rec/a", "name": "Standup"})
        self.assertIn("Standup", stub.status_label.setText.call_args[0][0])
        stub.setCursor.assert_called_once()

    def test_begin_falls_back_to_the_folder_name(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        MainWindow._begin_recording_load(stub, {"directory": "D:/rec/2026-12-18_0900"})
        self.assertIn("2026-12-18_0900", stub.status_label.setText.call_args[0][0])

    def test_end_clears_its_own_message_and_the_cursor(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        stub._loading_message = "Loading Standup..."
        stub.status_label.text.return_value = "Loading Standup..."
        MainWindow._end_recording_load(stub)
        stub.status_label.setText.assert_called_once_with("")
        stub.unsetCursor.assert_called_once()
        self.assertIsNone(stub._loading_message)

    def test_end_keeps_a_message_that_replaced_it(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        stub._loading_message = "Loading Standup..."
        stub.status_label.text.return_value = "Transcribing..."
        MainWindow._end_recording_load(stub)
        stub.status_label.setText.assert_not_called()
        stub.unsetCursor.assert_called_once()

    def test_end_without_a_load_does_nothing(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        stub._loading_message = None
        MainWindow._end_recording_load(stub)
        stub.unsetCursor.assert_not_called()

    def _select(self, building):
        from app.main_window import MainWindow
        stub = MagicMock()
        stub.config.data = {"ai": {}}
        stub._is_current_session.return_value = False
        stub.transcript_viewer.is_building.return_value = building
        with patch("app.main_window.Path") as path:
            path.return_value.__truediv__.return_value.exists.return_value = False
            MainWindow._on_recording_selected(stub, {"directory": "D:/rec/a", "audio_files": {}})
        return stub

    def test_selection_ends_the_load_when_no_rows_are_pending(self):
        stub = self._select(building=False)
        stub._begin_recording_load.assert_called_once()
        stub._end_recording_load.assert_called_once_with()

    def test_selection_leaves_the_load_open_while_rows_are_built(self):
        stub = self._select(building=True)
        stub._begin_recording_load.assert_called_once()
        stub._end_recording_load.assert_not_called()


class TestViewerSignalsRowsBuilt(unittest.TestCase):

    def _stub(self, count):
        from tests.test_transcript_viewer_batch import _make_stub
        return _make_stub(count)

    def test_is_building(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._stub(3)
        self.assertTrue(TranscriptViewer.is_building(stub))
        stub._build_queue = []
        self.assertFalse(TranscriptViewer.is_building(stub))

    def test_last_batch_emits(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._stub(5)
        TranscriptViewer._build_next_batch(stub)
        stub.rows_built.emit.assert_called_once_with()

    def test_earlier_batch_does_not_emit(self):
        from app.ui.transcript_viewer import TranscriptViewer, _BATCH_SIZE
        stub = self._stub(_BATCH_SIZE + 1)
        TranscriptViewer._build_next_batch(stub)
        stub.rows_built.emit.assert_not_called()

    def test_forced_build_emits(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._stub(5)
        TranscriptViewer._ensure_all_rows_built(stub)
        stub.rows_built.emit.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
