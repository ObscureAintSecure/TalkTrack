"""Generate Summary shows its loading state at once; the provider is made in the worker (#166)."""
import unittest
from unittest.mock import MagicMock, patch

from app import main_window
from app.main_window import MainWindow, SummarizeWorker


class TestSummarizeWorkerRun(unittest.TestCase):

    def _stub(self, provider):
        stub = MagicMock()
        stub._get_provider.return_value = provider
        stub._segments, stub._names, stub._notes, stub._instruction = [], {}, "", ""
        return stub

    def test_creates_the_provider_itself_and_emits_both_results(self):
        provider = MagicMock()
        provider.max_context_chars = 1000
        provider.complete.side_effect = ["the summary", "[]"]
        stub = self._stub(provider)
        SummarizeWorker.run(stub)
        stub._get_provider.assert_called_once_with()
        stub.summary_ready.emit.assert_called_once_with("the summary")
        stub.actions_ready.emit.assert_called_once_with([])
        stub.error.emit.assert_not_called()

    def test_provider_that_cannot_be_created_is_an_error(self):
        stub = self._stub(None)
        stub._get_provider.side_effect = KeyError("api_key")
        SummarizeWorker.run(stub)
        stub.error.emit.assert_called_once()
        stub.summary_ready.emit.assert_not_called()

    def test_no_provider_is_an_error(self):
        stub = self._stub(None)
        SummarizeWorker.run(stub)
        stub.error.emit.assert_called_once()


class TestRunSummarize(unittest.TestCase):

    def _stub(self, ai):
        stub = MagicMock()
        stub.config.data = {"ai": ai}
        stub._summarize_worker = None
        stub._current_session = {"directory": "D:/rec/a"}
        return stub

    def test_shows_loading_and_starts_without_creating_a_provider(self):
        stub = self._stub({"provider": "claude", "api_key": "k"})
        with patch.object(main_window, "SummarizeWorker") as worker, \
                patch("app.ai.provider_factory.create_provider") as create:
            MainWindow._run_summarize(stub)
        create.assert_not_called()
        stub._chat_provider.assert_not_called()
        stub.summary_panel.set_loading.assert_called_once()
        stub.action_items_panel.set_loading.assert_called_once()
        self.assertIs(worker.call_args[0][0], stub._chat_provider)
        self.assertIs(worker.return_value.session, stub._current_session)
        worker.return_value.start.assert_called_once()

    def test_does_nothing_without_a_configured_provider(self):
        stub = self._stub({"provider": "none"})
        with patch.object(main_window, "SummarizeWorker") as worker:
            MainWindow._run_summarize(stub)
        worker.assert_not_called()
        stub.summary_panel.set_loading.assert_not_called()

    def test_does_nothing_while_one_is_running(self):
        stub = self._stub({"provider": "claude", "api_key": "k"})
        stub._summarize_worker = MagicMock()
        stub._summarize_worker.isRunning.return_value = True
        with patch.object(main_window, "SummarizeWorker") as worker:
            MainWindow._run_summarize(stub)
        worker.assert_not_called()


if __name__ == "__main__":
    unittest.main()
