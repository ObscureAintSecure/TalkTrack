"""Chat history and salvaged metadata are written atomically and read defensively (#92)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _panel(session_dir, history):
    stub = MagicMock()
    stub._session_dir = session_dir
    stub._history = history
    return stub


class TestChatHistoryFile(unittest.TestCase):

    def test_save_is_atomic(self):
        from app.ui import chat_panel
        stub = _panel("D:/rec/a", [{"role": "user", "content": "q"}])
        with patch.object(chat_panel, "atomic_write_json") as write:
            chat_panel.ChatPanel._save_history(stub)
        self.assertEqual(write.call_args[0][0], Path("D:/rec/a") / "chat_history.json")
        self.assertEqual(write.call_args[0][1], stub._history)

    def test_failed_save_does_not_raise_or_drop_history(self):
        from app.ui import chat_panel
        history = [{"role": "user", "content": "q"}]
        stub = _panel("D:/rec/a", history)
        with patch.object(chat_panel, "atomic_write_json", side_effect=OSError("locked")):
            chat_panel.ChatPanel._save_history(stub)
        self.assertEqual(stub._history, history)

    def test_load_skips_malformed_entries(self):
        from app.ui.chat_panel import ChatPanel
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "chat_history.json").write_text(json.dumps([
                {"role": "user", "content": "q"},
                "junk", {"role": "user"}, {"role": 3, "content": "x"},
                {"role": "assistant", "content": "a"},
            ]), encoding="utf-8")
            stub = _panel(tmp, [])
            ChatPanel._load_history(stub)
        self.assertEqual(
            [c.args for c in stub._add_message.call_args_list],
            [("user", "q"), ("assistant", "a")],
        )

    def test_load_ignores_a_file_that_is_not_a_list(self):
        from app.ui.chat_panel import ChatPanel
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "chat_history.json").write_text('{"a": 1}', encoding="utf-8")
            stub = _panel(tmp, [])
            ChatPanel._load_history(stub)
        stub._add_message.assert_not_called()


class TestSalvageMetadataIsAtomic(unittest.TestCase):

    def test_written_through_atomic_io(self):
        import os, time
        from app.ui import recordings_list
        with tempfile.TemporaryDirectory() as tmp:
            rec = Path(tmp) / "2026-01-01_10-00-00"
            rec.mkdir()
            wav = rec / "combined_audio.wav"
            wav.write_bytes(b"\0" * 4096)
            old = time.time() - 3600
            os.utime(wav, (old, old)); os.utime(rec, (old, old))
            with patch.object(recordings_list, "atomic_write_json") as write:
                recordings_list.salvage_orphaned_recordings(tmp, min_age_seconds=600)
        self.assertEqual(write.call_args[0][0], rec / "metadata.json")
        self.assertTrue(write.call_args[0][1]["recovered"])


if __name__ == "__main__":
    unittest.main()
