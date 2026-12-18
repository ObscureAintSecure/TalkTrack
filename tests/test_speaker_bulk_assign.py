"""Tests for selecting several transcript lines and assigning them a speaker (#167)."""
import unittest
from unittest.mock import MagicMock

from app.transcription.transcriber import TranscriptResult, TranscriptSegment


def _seg(speaker, start=0.0):
    return TranscriptSegment(start=start, end=start + 1.0, text="hello", speaker=speaker)


def _viewer_stub(speakers):
    from app.ui.transcript_viewer import TranscriptViewer
    stub = MagicMock()
    stub._transcript = TranscriptResult(
        segments=[_seg(s, float(i)) for i, s in enumerate(speakers)]
    )
    stub._speaker_names = {}
    stub._speaker_colors = {s: "#fff" for s in speakers if s}
    stub.speakers_pending = False
    stub._selected = set()
    stub._select_anchor = -1
    stub._segment_widgets = []
    for seg in stub._transcript.segments:
        widget = MagicMock()
        widget._segment = seg
        stub._segment_widgets.append(widget)
    stub._set_selection = lambda sel: TranscriptViewer._set_selection(stub, sel)
    stub._menu_targets = lambda i: TranscriptViewer._menu_targets(stub, i)
    return stub


class TestNextSelection(unittest.TestCase):

    def _next(self, *args, **kwargs):
        from app.ui.transcript_viewer import next_selection
        return next_selection(*args, **kwargs)

    def test_ctrl_click_adds_a_line(self):
        self.assertEqual(self._next({1}, 1, 4, ctrl=True), ({1, 4}, 4))

    def test_ctrl_click_on_a_selected_line_removes_it(self):
        self.assertEqual(self._next({1, 4}, 4, 1, ctrl=True), ({4}, 1))

    def test_plain_click_clears_and_keeps_the_line_as_anchor(self):
        self.assertEqual(self._next({1, 4}, 4, 2), (set(), 2))

    def test_shift_click_selects_the_range_from_the_anchor(self):
        self.assertEqual(self._next({2}, 2, 5, shift=True), ({2, 3, 4, 5}, 2))

    def test_shift_click_works_upwards(self):
        self.assertEqual(self._next({5}, 5, 3, shift=True), ({3, 4, 5}, 5))

    def test_shift_click_replaces_an_earlier_selection(self):
        self.assertEqual(self._next({0, 5}, 5, 6, shift=True), ({5, 6}, 5))

    def test_ctrl_shift_click_adds_the_range(self):
        self.assertEqual(
            self._next({0, 5}, 5, 6, ctrl=True, shift=True), ({0, 5, 6}, 5)
        )

    def test_shift_click_without_an_anchor_selects_the_line(self):
        self.assertEqual(self._next(set(), -1, 3, shift=True), ({3}, 3))

    def test_does_not_change_the_set_passed_in(self):
        selected = {1}
        self._next(selected, 1, 4, ctrl=True)
        self.assertEqual(selected, {1})


class TestViewerSelection(unittest.TestCase):

    def test_row_click_marks_the_rows(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote", "You"])
        TranscriptViewer._on_row_clicked(stub, 0, True, False)
        TranscriptViewer._on_row_clicked(stub, 2, True, False)
        self.assertEqual(stub._selected, {0, 2})
        stub._segment_widgets[0].set_selected.assert_called_with(True)
        stub._segment_widgets[1].set_selected.assert_not_called()
        stub._segment_widgets[2].set_selected.assert_called_with(True)

    def test_plain_click_unmarks_them(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote", "You"])
        TranscriptViewer._on_row_clicked(stub, 0, True, False)
        TranscriptViewer._on_row_clicked(stub, 1, False, False)
        self.assertEqual(stub._selected, set())
        stub._segment_widgets[0].set_selected.assert_called_with(False)

    def test_menu_on_a_selected_line_targets_the_selection(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote", "You"])
        stub._selected = {2, 0}
        self.assertEqual(TranscriptViewer._menu_targets(stub, 0), [0, 2])
        self.assertEqual(stub._selected, {0, 2})

    def test_menu_on_another_line_targets_it_and_drops_the_selection(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote", "You"])
        stub._selected = {0, 2}
        self.assertEqual(TranscriptViewer._menu_targets(stub, 1), [1])
        self.assertEqual(stub._selected, set())
        stub._segment_widgets[0].set_selected.assert_called_with(False)

    def test_menu_without_selection_targets_the_line(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote"])
        self.assertEqual(TranscriptViewer._menu_targets(stub, 1), [1])


class TestBulkReassign(unittest.TestCase):

    def test_all_lines_move_with_one_refresh_and_one_save(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "You", "Remote", "You"])
        TranscriptViewer._reassign_speakers(stub, [0, 1, 2], "Remote")
        self.assertEqual(
            [s.speaker for s in stub._transcript.segments],
            ["Remote", "Remote", "Remote", "You"],
        )
        self.assertEqual(stub._transcript.segments[0].original_speaker, "You")
        self.assertIsNone(stub._transcript.segments[2].original_speaker)
        stub._refresh_speakers.assert_called_once_with()
        stub.transcript_changed.emit.assert_called_once_with()
        stub.speaker_reassigned.emit.assert_called_once_with()

    def test_nothing_to_change_saves_nothing(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "You"])
        TranscriptViewer._reassign_speakers(stub, [0, 1], "You")
        stub._refresh_speakers.assert_not_called()
        stub.transcript_changed.emit.assert_not_called()

    def test_blocked_while_speakers_are_being_identified(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "You"])
        stub.speakers_pending = True
        TranscriptViewer._reassign_speakers(stub, [0, 1], "Remote")
        self.assertEqual(stub._transcript.segments[0].speaker, "You")
        stub.transcript_changed.emit.assert_not_called()

    def test_revert_sends_each_line_to_its_own_detected_speaker(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["You", "Remote", "SPEAKER_00"])
        stub._transcript.segments[0].reassign_speaker("SPEAKER_00")
        stub._transcript.segments[1].reassign_speaker("SPEAKER_00")
        TranscriptViewer._reassign_speakers(stub, [0, 1, 2], None)
        self.assertEqual(
            [s.speaker for s in stub._transcript.segments],
            ["You", "Remote", "SPEAKER_00"],
        )
        self.assertIsNone(stub._transcript.segments[0].original_speaker)
        stub.transcript_changed.emit.assert_called_once_with()

    def test_new_speaker_gets_one_id_for_all_lines(self):
        from app.ui.transcript_viewer import TranscriptViewer
        stub = _viewer_stub(["SPEAKER_00", "SPEAKER_01", "SPEAKER_00"])
        TranscriptViewer._assign_new_speaker(stub, [0, 2])
        stub._reassign_speakers.assert_called_once_with([0, 2], "SPEAKER_02")


if __name__ == "__main__":
    unittest.main()
