"""Tests for HTML report generation."""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.utils.html_report import generate_report


class TestGenerateReport(unittest.TestCase):
    """Test generate_report produces valid self-contained HTML."""

    def _make_recording(self, tmp, **overrides):
        rec_dir = Path(tmp) / "recording_20260101_120000"
        rec_dir.mkdir(parents=True)
        meta = {
            "id": "20260101_120000",
            "directory": str(rec_dir),
            "started_at": "2026-01-01T12:00:00",
            "duration": 300.5,
            "name": "Team standup",
            "capture_mode": "per_app",
        }
        meta.update(overrides.get("metadata", {}))
        (rec_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")

        transcript = {
            "segments": [
                {"start": 0.0, "end": 5.0, "text": "Hello everyone.", "speaker": "SPEAKER_00", "confidence": 0.9},
                {"start": 5.0, "end": 12.3, "text": "Let's get started.", "speaker": "SPEAKER_01", "confidence": 0.85},
            ],
            "language": "en",
            "duration": 300.5,
        }
        (rec_dir / "transcript.json").write_text(json.dumps(transcript), encoding="utf-8")

        names = {"SPEAKER_00": "Alice", "SPEAKER_01": "Bob"}
        (rec_dir / "speaker_names.json").write_text(json.dumps(names), encoding="utf-8")

        (rec_dir / "summary.md").write_text("Quick sync on sprint progress.", encoding="utf-8")

        actions = [
            {"task": "Review PR #42", "assignee": "Alice", "completed": False},
            {"task": "Update docs", "assignee": "Bob", "completed": True},
        ]
        (rec_dir / "action_items.json").write_text(json.dumps(actions), encoding="utf-8")

        (rec_dir / "notes.txt").write_text("[12:01:30] Alice mentioned deadline\nGeneral note", encoding="utf-8")
        return rec_dir

    def test_basic_report(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp)
            html = generate_report(rec_dir)
            self.assertIn("<!DOCTYPE html>", html)
            self.assertIn("Team standup", html)
            self.assertIn("Alice", html)
            self.assertIn("Bob", html)
            self.assertIn("Hello everyone.", html)
            self.assertIn("Quick sync on sprint progress.", html)
            self.assertIn("Review PR #42", html)
            self.assertIn("Alice mentioned deadline", html)

    def test_missing_optional_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp)
            os.unlink(rec_dir / "summary.md")
            os.unlink(rec_dir / "action_items.json")
            os.unlink(rec_dir / "notes.txt")
            html = generate_report(rec_dir)
            self.assertIn("<!DOCTYPE html>", html)
            self.assertIn("Hello everyone.", html)
            self.assertNotIn("Summary", html)

    def test_no_transcript(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp)
            os.unlink(rec_dir / "transcript.json")
            html = generate_report(rec_dir)
            self.assertIn("<!DOCTYPE html>", html)
            self.assertIn("Team standup", html)
            self.assertIn("No transcript", html)

    def test_speaker_colors_cycle(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp)
            html = generate_report(rec_dir)
            self.assertIn("#89b4fa", html)
            self.assertIn("#a6e3a1", html)

    def test_duration_formatted(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp)
            html = generate_report(rec_dir)
            self.assertIn("5:00", html)

    def test_action_items_completed_styling(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp)
            html = generate_report(rec_dir)
            self.assertIn("line-through", html)

    def test_html_escaping(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = self._make_recording(tmp, metadata={"name": "Test <script>alert(1)</script>"})
            html = generate_report(rec_dir)
            self.assertNotIn("<script>alert(1)</script>", html)
            self.assertIn("&lt;script&gt;", html)
