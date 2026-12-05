"""Tests for RecordingsList.refresh snapshot-based diffing (#114)."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock


def _make_recording(tmp, name, duration=60.0, with_transcript=False):
    """Create a minimal recording directory on disk."""
    rec_dir = Path(tmp) / name
    rec_dir.mkdir(parents=True, exist_ok=True)
    metadata = {
        "id": name,
        "directory": str(rec_dir),
        "name": f"Test {name}",
        "started_at": "2026-01-01T10:00:00",
        "duration": duration,
        "audio_files": {"combined": str(rec_dir / "combined_audio.mp3")},
    }
    (rec_dir / "metadata.json").write_text(json.dumps(metadata))
    if with_transcript:
        (rec_dir / "transcript.json").write_text("[]")
    return rec_dir, metadata


class TestSnapshotSkip(unittest.TestCase):
    """refresh() with unchanged disk state skips the rebuild."""

    def test_no_rebuild_when_snapshot_matches(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir, meta = _make_recording(tmp, "rec_a")

            stub = MagicMock()
            stub.recordings_dir = Path(tmp)
            stub._recordings = [meta]
            stub._dir_snapshot = {}
            stub.list_widget = MagicMock()
            stub._format_duration = MagicMock(return_value="1m 0s")

            from app.ui.recordings_list import RecordingsList

            # First call builds snapshot
            RecordingsList.refresh(stub)
            stub.list_widget.clear.assert_called()
            first_snapshot = dict(stub._dir_snapshot)
            self.assertTrue(first_snapshot)

            stub.list_widget.reset_mock()

            # Second call: nothing changed on disk → skip
            RecordingsList.refresh(stub)
            stub.list_widget.clear.assert_not_called()

    def test_rebuild_when_metadata_changes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir, meta = _make_recording(tmp, "rec_b")

            stub = MagicMock()
            stub.recordings_dir = Path(tmp)
            stub._recordings = [meta]
            stub._dir_snapshot = {}
            stub.list_widget = MagicMock()
            stub._format_duration = MagicMock(return_value="1m 0s")

            from app.ui.recordings_list import RecordingsList

            RecordingsList.refresh(stub)
            stub.list_widget.reset_mock()

            # Touch metadata (change mtime)
            meta_path = rec_dir / "metadata.json"
            meta["name"] = "Renamed"
            meta_path.write_text(json.dumps(meta))

            RecordingsList.refresh(stub)
            stub.list_widget.clear.assert_called()

    def test_rebuild_when_transcript_appears(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir, meta = _make_recording(tmp, "rec_c")

            stub = MagicMock()
            stub.recordings_dir = Path(tmp)
            stub._recordings = [meta]
            stub._dir_snapshot = {}
            stub.list_widget = MagicMock()
            stub._format_duration = MagicMock(return_value="1m 0s")

            from app.ui.recordings_list import RecordingsList

            RecordingsList.refresh(stub)
            stub.list_widget.reset_mock()

            # Add transcript.json without touching metadata
            (rec_dir / "transcript.json").write_text("[]")

            RecordingsList.refresh(stub)
            stub.list_widget.clear.assert_called()


class TestMetadataCache(unittest.TestCase):

    def test_unchanged_recording_uses_cached_metadata(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir, meta = _make_recording(tmp, "rec_d")

            stub = MagicMock()
            stub.recordings_dir = Path(tmp)
            stub._recordings = []
            stub._dir_snapshot = {}
            stub.list_widget = MagicMock()
            stub._format_duration = MagicMock(return_value="1m 0s")

            from app.ui.recordings_list import RecordingsList

            # First refresh reads from disk
            RecordingsList.refresh(stub)
            self.assertEqual(len(stub._recordings), 1)
            self.assertEqual(stub._recordings[0]["name"], "Test rec_d")

            # Add a second recording — first should use cache
            rec_dir2, meta2 = _make_recording(tmp, "rec_e")
            stub.list_widget.reset_mock()

            RecordingsList.refresh(stub)
            self.assertEqual(len(stub._recordings), 2)

    def test_empty_dir_clears_list(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            stub = MagicMock()
            stub.recordings_dir = Path(tmp)
            stub._recordings = [{"directory": "fake"}]
            stub._dir_snapshot = {"fake": (1, False)}
            stub.list_widget = MagicMock()
            stub._format_duration = MagicMock(return_value="0s")

            from app.ui.recordings_list import RecordingsList
            RecordingsList.refresh(stub)

            stub.list_widget.clear.assert_called()
            self.assertEqual(len(stub._recordings), 0)


if __name__ == "__main__":
    unittest.main()
