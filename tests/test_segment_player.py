"""Tests for SegmentPlayer audio clip playback."""
import time
import unittest
from unittest.mock import patch, MagicMock
import numpy as np


class TestSegmentPlayer(unittest.TestCase):

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_play_segment_extracts_correct_samples(self, mock_sd, mock_sf):
        """Playing from 1.0s to 2.0s at 16000Hz should extract samples 16000-32000."""
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(80000, dtype=np.float32)
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_segment("test.wav", 1.0, 2.0)

        mock_sd.play.assert_called_once()
        played_data = mock_sd.play.call_args[0][0]
        self.assertEqual(len(played_data), 16000)
        self.assertEqual(mock_sd.play.call_args[1]["samplerate"], 16000)

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_stop_calls_sounddevice_stop(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        player = SegmentPlayer()
        player.stop()
        mock_sd.stop.assert_called_once()

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_play_segment_caches_audio_file(self, mock_sd, mock_sf):
        """Loading the same file twice should only call sf.read once."""
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(80000, dtype=np.float32)
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_segment("test.wav", 0.0, 1.0)
        player.play_segment("test.wav", 1.0, 2.0)

        self.assertEqual(mock_sf.read.call_count, 1)

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_play_segment_stops_previous_before_playing(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(80000, dtype=np.float32)
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_segment("test.wav", 0.0, 1.0)
        player.play_segment("test.wav", 1.0, 2.0)

        # stop() called before each play
        self.assertEqual(mock_sd.stop.call_count, 2)

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_play_clamps_to_audio_length(self, mock_sd, mock_sf):
        """End time beyond audio length should clamp to end of file."""
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(16000, dtype=np.float32)  # 1 second
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_segment("test.wav", 0.5, 5.0)

        played_data = mock_sd.play.call_args[0][0]
        self.assertEqual(len(played_data), 8000)  # only 0.5s available


class TestPlayRange(unittest.TestCase):

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_play_range_sends_full_span_to_sounddevice(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(160000, dtype=np.float32)  # 10 seconds at 16kHz
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_range("test.wav", 1.0, 8.0)

        mock_sd.play.assert_called_once()
        played_data = mock_sd.play.call_args[0][0]
        self.assertEqual(len(played_data), 112000)  # 7 seconds

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_play_range_clamps_to_audio_length(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(32000, dtype=np.float32)  # 2 seconds
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_range("test.wav", 1.0, 99.0)

        played_data = mock_sd.play.call_args[0][0]
        self.assertEqual(len(played_data), 16000)  # only 1 second available


class TestCurrentPosition(unittest.TestCase):

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_position_advances_from_range_start(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(160000, dtype=np.float32)
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_range("test.wav", 5.0, 10.0)

        pos = player.current_position()
        self.assertIsNotNone(pos)
        self.assertGreaterEqual(pos, 5.0)
        self.assertLess(pos, 5.5)

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_position_none_when_not_playing(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        player = SegmentPlayer()
        self.assertIsNone(player.current_position())

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_position_none_after_stop(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(160000, dtype=np.float32)
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_range("test.wav", 5.0, 10.0)
        player.stop()
        self.assertIsNone(player.current_position())

    @patch("app.audio.segment_player.sf")
    @patch("app.audio.segment_player.sd")
    def test_position_tracks_play_segment_too(self, mock_sd, mock_sf):
        from app.audio.segment_player import SegmentPlayer

        audio_data = np.zeros(160000, dtype=np.float32)
        mock_sf.read.return_value = (audio_data, 16000)

        player = SegmentPlayer()
        player.play_segment("test.wav", 3.0, 4.0)

        pos = player.current_position()
        self.assertIsNotNone(pos)
        self.assertGreaterEqual(pos, 3.0)


class TestContinuousHighlight(unittest.TestCase):
    """TranscriptViewer._on_position_tick advances highlight based on position."""

    def _viewer(self, *seg_times):
        from unittest.mock import MagicMock
        from app.transcription.transcriber import TranscriptSegment, TranscriptResult
        stub = MagicMock()
        stub._transcript = TranscriptResult(segments=[
            TranscriptSegment(start=s, end=e, text=f"seg{i}")
            for i, (s, e) in enumerate(seg_times)
        ])
        stub._segment_widgets = [MagicMock() for _ in seg_times]
        stub._playing_index = 0
        stub._continuous_play = True
        stub._user_scrolled = False
        stub._programmatic_scroll = False
        return stub

    def test_highlight_advances_when_position_reaches_next_segment(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._viewer((0.0, 3.0), (3.5, 6.0), (7.0, 10.0))
        stub._player.current_position.return_value = 4.0
        TranscriptViewer._on_position_tick(stub)
        self.assertEqual(stub._playing_index, 1)
        stub._set_highlight.assert_called_with(1)

    def test_highlight_skips_to_correct_segment(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._viewer((0.0, 3.0), (3.5, 6.0), (7.0, 10.0))
        stub._player.current_position.return_value = 8.0
        TranscriptViewer._on_position_tick(stub)
        self.assertEqual(stub._playing_index, 2)

    def test_no_change_when_still_in_same_segment(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._viewer((0.0, 3.0), (3.5, 6.0))
        stub._player.current_position.return_value = 1.5
        TranscriptViewer._on_position_tick(stub)
        self.assertEqual(stub._playing_index, 0)
        stub._clear_highlight.assert_not_called()

    def test_no_crash_when_position_is_none(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = self._viewer((0.0, 3.0))
        stub._player.current_position.return_value = None
        TranscriptViewer._on_position_tick(stub)
        self.assertEqual(stub._playing_index, 0)


if __name__ == "__main__":
    unittest.main()
