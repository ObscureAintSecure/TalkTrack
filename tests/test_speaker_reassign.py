"""Tests for reassigning one transcript line to another speaker (#162)."""
import unittest
from unittest.mock import MagicMock

from app.transcription.transcriber import TranscriptResult, TranscriptSegment


def _seg(speaker, start=0.0, text="hello"):
    return TranscriptSegment(start=start, end=start + 1.0, text=text, speaker=speaker)


class TestReassignSpeaker(unittest.TestCase):

    def test_changes_speaker_and_remembers_detected_one(self):
        seg = _seg("SPEAKER_00")
        self.assertTrue(seg.reassign_speaker("SPEAKER_01"))
        self.assertEqual(seg.speaker, "SPEAKER_01")
        self.assertEqual(seg.original_speaker, "SPEAKER_00")

    def test_same_speaker_is_a_no_op(self):
        seg = _seg("You")
        self.assertFalse(seg.reassign_speaker("You"))
        self.assertIsNone(seg.original_speaker)

    def test_second_reassignment_keeps_the_detected_speaker(self):
        seg = _seg("You")
        seg.reassign_speaker("Remote")
        seg.reassign_speaker("SPEAKER_02")
        self.assertEqual(seg.speaker, "SPEAKER_02")
        self.assertEqual(seg.original_speaker, "You")

    def test_back_to_detected_speaker_clears_the_override(self):
        seg = _seg("You")
        seg.reassign_speaker("Remote")
        self.assertTrue(seg.reassign_speaker("You"))
        self.assertEqual(seg.speaker, "You")
        self.assertIsNone(seg.original_speaker)

    def test_unlabelled_line_remembers_it_had_no_speaker(self):
        seg = _seg("")
        seg.reassign_speaker("SPEAKER_00")
        self.assertEqual(seg.original_speaker, "")


class TestPersistence(unittest.TestCase):

    def test_untouched_segment_writes_no_original_speaker(self):
        self.assertNotIn("original_speaker", _seg("You").to_dict())

    def test_round_trip_keeps_override(self):
        seg = _seg("You")
        seg.reassign_speaker("Remote")
        data = seg.to_dict()
        self.assertEqual(data["speaker"], "Remote")
        self.assertEqual(data["original_speaker"], "You")
        loaded = TranscriptSegment.from_dict(data)
        self.assertEqual(loaded.speaker, "Remote")
        self.assertEqual(loaded.original_speaker, "You")

    def test_round_trip_keeps_empty_original(self):
        seg = _seg("")
        seg.reassign_speaker("SPEAKER_00")
        loaded = TranscriptSegment.from_dict(seg.to_dict())
        self.assertEqual(loaded.original_speaker, "")

    def test_old_transcripts_load_without_override(self):
        loaded = TranscriptSegment.from_dict(
            {"start": 0, "end": 1, "text": "x", "speaker": "You"}
        )
        self.assertIsNone(loaded.original_speaker)


class TestDownstreamUsesReassignedSpeaker(unittest.TestCase):

    def setUp(self):
        self.result = TranscriptResult(segments=[_seg("SPEAKER_00"), _seg("SPEAKER_00", 1.0)])
        self.names = {"SPEAKER_00": "Alice", "SPEAKER_01": "Bob"}
        self.result.segments[1].reassign_speaker("SPEAKER_01")

    def test_exports(self):
        self.assertIn("[Bob] hello", self.result.to_text(self.names).splitlines()[1])
        self.assertIn("[Bob] hello", self.result.to_srt(self.names))
        self.assertIn("Bob: hello", self.result.to_plain_text(self.names))
        self.assertEqual(
            self.result.to_dict(self.names)["segments"][1]["speaker_name"], "Bob"
        )

    def test_chat_and_summary_context(self):
        from app.ai.chat import build_chat_context
        from app.ai.summarizer import build_summary_prompt
        self.assertIn("Bob", build_chat_context(self.result.segments, self.names))
        self.assertIn("Bob", build_summary_prompt(self.result.segments, self.names))


class TestNewSpeakerId(unittest.TestCase):

    def test_first_free_number(self):
        from app.ui.speaker_name_panel import new_speaker_id
        self.assertEqual(new_speaker_id(["SPEAKER_00", "SPEAKER_01"]), "SPEAKER_02")

    def test_simple_mode_labels(self):
        from app.ui.speaker_name_panel import new_speaker_id
        self.assertEqual(new_speaker_id(["You", "Remote"]), "SPEAKER_00")

    def test_fills_gap(self):
        from app.ui.speaker_name_panel import new_speaker_id
        self.assertEqual(new_speaker_id(["SPEAKER_00", "SPEAKER_02"]), "SPEAKER_01")


def _viewer_stub(speakers):
    stub = MagicMock()
    stub._transcript = TranscriptResult(
        segments=[_seg(s, float(i)) for i, s in enumerate(speakers)]
    )
    stub._speaker_names = {}
    stub._speaker_colors = {}
    stub.speakers_pending = False
    stub._segment_widgets = []
    for seg in stub._transcript.segments:
        widget = MagicMock()
        widget._segment = seg
        stub._segment_widgets.append(widget)
    return stub


class TestViewerReassign(unittest.TestCase):

    def test_reassigns_refreshes_and_signals(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote"])
        TranscriptViewer._reassign_speakers(stub, [0], "Remote")
        self.assertEqual(stub._transcript.segments[0].speaker, "Remote")
        stub._refresh_speakers.assert_called_once_with()
        stub.transcript_changed.emit.assert_called_once_with()
        stub.speaker_reassigned.emit.assert_called_once_with()

    def test_same_speaker_does_nothing(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote"])
        TranscriptViewer._reassign_speakers(stub, [0], "You")
        stub._refresh_speakers.assert_not_called()
        stub.transcript_changed.emit.assert_not_called()

    def test_blocked_while_speakers_are_being_identified(self):
        """The diarization worker sets .speaker on these same objects (#134)."""
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote"])
        stub.speakers_pending = True
        TranscriptViewer._reassign_speakers(stub, [0], "Remote")
        self.assertEqual(stub._transcript.segments[0].speaker, "You")
        stub.transcript_changed.emit.assert_not_called()

    def test_new_speaker_avoids_ids_in_use_reverted_or_named(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["SPEAKER_00", "SPEAKER_01"])
        stub._transcript.segments[1].reassign_speaker("SPEAKER_00")  # 01 only as original
        stub._speaker_names = {"SPEAKER_02": "Carol"}                # named, no lines left
        TranscriptViewer._assign_new_speaker(stub, [0])
        stub._reassign_speakers.assert_called_once_with([0], "SPEAKER_03")


class TestViewerRefreshSpeakers(unittest.TestCase):

    def test_rows_and_panel_follow_the_new_speaker_set(self):
        from app.ui.transcript_viewer import TranscriptViewer, SPEAKER_COLORS
        stub = _viewer_stub(["Remote", "You"])
        stub._speaker_names = {"You": "Buddy"}
        stub._jump_speaker = "You"
        stub._jump_index = 1
        stub._assign_speaker_colors = lambda: TranscriptViewer._assign_speaker_colors(stub)
        stub._transcript.segments[0].reassign_speaker("SPEAKER_00")

        TranscriptViewer._refresh_speakers(stub)

        # sorted: SPEAKER_00, You
        self.assertEqual(
            stub._speaker_colors,
            {"SPEAKER_00": SPEAKER_COLORS[0], "You": SPEAKER_COLORS[1]},
        )
        stub._segment_widgets[0].update_speaker.assert_called_once_with(
            stub._speaker_names, SPEAKER_COLORS[0]
        )
        stub._segment_widgets[1].update_speaker.assert_called_once_with(
            stub._speaker_names, SPEAKER_COLORS[1]
        )
        stub.speaker_panel.set_speakers.assert_called_once_with(
            stub._transcript.segments, stub._speaker_names,
            voice_matches=stub.speaker_panel._voice_matches,
        )
        self.assertIsNone(stub._jump_speaker)
        self.assertEqual(stub._jump_index, -1)


class TestMainWindowFollowsReassignment(unittest.TestCase):

    def test_header_count_and_chat_context_update(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        stub._current_session = {"directory": "x"}
        stub.transcript_viewer.get_speaker_count.return_value = 3

        MainWindow._on_speaker_reassigned(stub)

        stub.recording_header.set_recording.assert_called_once_with(
            stub._current_session, speaker_count=3
        )
        stub._update_chat_context.assert_called_once_with()

    def test_preview_marks_speakers_pending(self):
        from app.main_window import MainWindow
        stub = MagicMock()
        stub._is_current_session.return_value = True
        MainWindow._show_transcript_preview(stub, MagicMock(), {"directory": "x"})
        self.assertIs(stub.transcript_viewer.speakers_pending, True)


if __name__ == "__main__":
    unittest.main()
