"""Tests for TranscriptViewer batched row building (#122)."""
import unittest
from unittest.mock import MagicMock, patch


class TestBatchConstants(unittest.TestCase):

    def test_initial_batch_positive(self):
        from app.ui.transcript_viewer import _INITIAL_BATCH
        self.assertGreater(_INITIAL_BATCH, 0)

    def test_batch_size_positive(self):
        from app.ui.transcript_viewer import _BATCH_SIZE
        self.assertGreater(_BATCH_SIZE, 0)


def _make_stub(segment_count):
    from app.transcription.transcriber import TranscriptSegment
    stub = MagicMock()
    stub._segment_widgets = []
    stub._build_queue = list(range(segment_count))
    stub._loading_label = MagicMock()
    stub._speaker_colors = {}
    stub._speaker_names = {}
    stub._segments_container = MagicMock()
    stub._segments_layout = MagicMock()
    stub._build_timer = MagicMock()
    stub._total_segments = segment_count

    segments = [
        TranscriptSegment(
            text=f"seg {i}", start=float(i), end=float(i + 1),
            speaker=f"S{i % 3}",
        )
        for i in range(segment_count)
    ]
    transcript = MagicMock()
    transcript.segments = segments
    stub._transcript = transcript

    def fake_build(i, seg, _widgets=stub._segment_widgets):
        _widgets.append(MagicMock())
    stub._build_segment_widget = fake_build

    return stub


class TestEnsureAllRowsBuilt(unittest.TestCase):

    def test_drains_queue(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _make_stub(100)
        TranscriptViewer._ensure_all_rows_built(stub)

        self.assertEqual(len(stub._build_queue), 0)
        self.assertEqual(len(stub._segment_widgets), 100)
        stub._build_timer.stop.assert_called_once()

    def test_noop_when_queue_empty(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _make_stub(0)
        stub._build_queue = []
        TranscriptViewer._ensure_all_rows_built(stub)
        stub._build_timer.stop.assert_not_called()

    def test_removes_loading_label(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _make_stub(10)
        label = stub._loading_label

        TranscriptViewer._ensure_all_rows_built(stub)

        stub._segments_layout.removeWidget.assert_called_with(label)
        label.deleteLater.assert_called_once()
        self.assertIsNone(stub._loading_label)

    def test_adds_stretch_when_done(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _make_stub(5)
        TranscriptViewer._ensure_all_rows_built(stub)
        stub._segments_layout.addStretch.assert_called_once()


class TestBuildNextBatch(unittest.TestCase):

    def test_processes_one_batch(self):
        from app.ui.transcript_viewer import TranscriptViewer, _BATCH_SIZE
        stub = _make_stub(_BATCH_SIZE + 10)

        TranscriptViewer._build_next_batch(stub)

        self.assertEqual(len(stub._segment_widgets), _BATCH_SIZE)
        self.assertEqual(len(stub._build_queue), 10)
        stub._build_timer.start.assert_called_with(0)

    def test_final_batch_adds_stretch(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _make_stub(5)
        label = stub._loading_label

        TranscriptViewer._build_next_batch(stub)

        self.assertEqual(len(stub._build_queue), 0)
        stub._segments_layout.addStretch.assert_called_once()
        label.deleteLater.assert_called_once()
        self.assertIsNone(stub._loading_label)

    def test_updates_loading_text_between_batches(self):
        from app.ui.transcript_viewer import TranscriptViewer, _BATCH_SIZE
        stub = _make_stub(_BATCH_SIZE * 2)
        label = stub._loading_label

        TranscriptViewer._build_next_batch(stub)

        label.setText.assert_called_once()
        self.assertIn(str(_BATCH_SIZE), label.setText.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
