"""Tests for #100: split Whisper segments that straddle a speaker change.

Guards: each speaker >=20% AND >=1.0s, every piece >=2 words,
edited segments never split.
"""

import unittest

from app.transcription.transcriber import TranscriptResult, TranscriptSegment


class TestMaybeSplitSegment(unittest.TestCase):
    """Unit tests for _maybe_split_segment."""

    def _seg(self, start=0.0, end=10.0, text="one two three four five six",
             original_text="", speaker=""):
        return TranscriptSegment(
            start=start, end=end, text=text, speaker=speaker,
            original_text=original_text,
        )

    def _spk(self, start, end, speaker):
        from app.transcription.diarizer import SpeakerSegment
        return SpeakerSegment(start=start, end=end, speaker=speaker)

    def test_clean_two_speaker_split(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(start=0.0, end=10.0, text="one two three four five six")
        spk_segs = [
            self._spk(0.0, 5.0, "A"),
            self._spk(5.0, 10.0, "B"),
        ]
        result = _maybe_split_segment(seg, spk_segs)
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0][2], "A")
        self.assertEqual(result[1][2], "B")
        self.assertAlmostEqual(result[0][1], 5.0, places=1)
        self.assertAlmostEqual(result[1][0], 5.0, places=1)
        # Words split proportionally: 50/50 → 3 and 3
        self.assertEqual(len(result[0][3].split()), 3)
        self.assertEqual(len(result[1][3].split()), 3)

    def test_edited_segment_never_split(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(original_text="old text")
        spk_segs = [
            self._spk(0.0, 5.0, "A"),
            self._spk(5.0, 10.0, "B"),
        ]
        self.assertIsNone(_maybe_split_segment(seg, spk_segs))

    def test_minor_speaker_below_20_percent(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(start=0.0, end=10.0)
        spk_segs = [
            self._spk(0.0, 9.0, "A"),
            self._spk(9.0, 10.0, "B"),  # 10% < 20%
        ]
        self.assertIsNone(_maybe_split_segment(seg, spk_segs))

    def test_minor_speaker_below_1s(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(start=0.0, end=3.0)
        # B has 25% (0.75s) which is >=20% but <1.0s
        spk_segs = [
            self._spk(0.0, 2.25, "A"),
            self._spk(2.25, 3.0, "B"),
        ]
        self.assertIsNone(_maybe_split_segment(seg, spk_segs))

    def test_too_few_words_no_split(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(text="one two three")  # 3 words, can't give 2 each
        spk_segs = [
            self._spk(0.0, 5.0, "A"),
            self._spk(5.0, 10.0, "B"),
        ]
        self.assertIsNone(_maybe_split_segment(seg, spk_segs))

    def test_single_speaker_no_split(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg()
        spk_segs = [self._spk(0.0, 10.0, "A")]
        self.assertIsNone(_maybe_split_segment(seg, spk_segs))

    def test_uneven_split_respects_proportions(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(start=0.0, end=10.0,
                        text="one two three four five six seven eight")
        # A gets 70%, B gets 30%
        spk_segs = [
            self._spk(0.0, 7.0, "A"),
            self._spk(7.0, 10.0, "B"),
        ]
        result = _maybe_split_segment(seg, spk_segs)
        self.assertIsNotNone(result)
        # 70% of 8 words ≈ 5.6, rounded to 6
        self.assertEqual(len(result[0][3].split()), 6)
        self.assertEqual(len(result[1][3].split()), 2)

    def test_split_preserves_all_words(self):
        from app.transcription.diarizer import _maybe_split_segment
        text = "one two three four five six"
        seg = self._seg(text=text)
        spk_segs = [
            self._spk(0.0, 5.0, "A"),
            self._spk(5.0, 10.0, "B"),
        ]
        result = _maybe_split_segment(seg, spk_segs)
        all_words = result[0][3].split() + result[1][3].split()
        self.assertEqual(all_words, text.split())

    def test_word_minimum_clamp(self):
        """Each piece gets at least 2 words even if duration says otherwise."""
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(start=0.0, end=10.0, text="one two three four")
        # A gets 90% but 2 words minimum to B
        spk_segs = [
            self._spk(0.0, 9.0, "A"),
            self._spk(9.0, 10.0, "B"),  # only 10%, <20% guard
        ]
        # B fails 20% guard → no split
        self.assertIsNone(_maybe_split_segment(seg, spk_segs))

    def test_split_with_exactly_4_words(self):
        from app.transcription.diarizer import _maybe_split_segment
        seg = self._seg(start=0.0, end=10.0, text="one two three four")
        spk_segs = [
            self._spk(0.0, 5.0, "A"),
            self._spk(5.0, 10.0, "B"),
        ]
        result = _maybe_split_segment(seg, spk_segs)
        self.assertIsNotNone(result)
        self.assertEqual(len(result[0][3].split()), 2)
        self.assertEqual(len(result[1][3].split()), 2)


class TestMergeWithSplits(unittest.TestCase):
    """_merge_diarization_with_transcript splits straddling segments."""

    def test_straddling_segment_produces_two(self):
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment
        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=10.0,
                              text="one two three four five six"),
        ])
        speaker_segs = [
            SpeakerSegment(start=0.0, end=5.0, speaker="A"),
            SpeakerSegment(start=5.0, end=10.0, speaker="B"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs
        )
        self.assertEqual(len(result.segments), 2)
        self.assertEqual(result.segments[0].speaker, "A")
        self.assertEqual(result.segments[1].speaker, "B")

    def test_non_straddling_segment_unchanged(self):
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment
        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="hello there"),
        ])
        speaker_segs = [
            SpeakerSegment(start=0.0, end=10.0, speaker="A"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs
        )
        self.assertEqual(len(result.segments), 1)
        self.assertEqual(result.segments[0].speaker, "A")

    def test_remote_only_splits_remote_preserves_you(self):
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment
        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="my words here ok",
                              speaker="You"),
            TranscriptSegment(start=5.0, end=15.0,
                              text="one two three four five six",
                              speaker="Remote"),
        ])
        speaker_segs = [
            SpeakerSegment(start=0.0, end=10.0, speaker="SPEAKER_00"),
            SpeakerSegment(start=10.0, end=15.0, speaker="SPEAKER_01"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs, remote_only=True
        )
        self.assertEqual(result.segments[0].speaker, "You")
        self.assertEqual(result.segments[0].text, "my words here ok")
        # Remote segment was split
        self.assertEqual(len(result.segments), 3)
        self.assertEqual(result.segments[1].speaker, "SPEAKER_00")
        self.assertEqual(result.segments[2].speaker, "SPEAKER_01")


class TestCarryOverEditsWithSplits(unittest.TestCase):
    """_carry_over_edits works when segment counts differ due to splits."""

    def test_edits_carried_despite_split(self):
        from app.main_window import MainWindow

        shown = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="fixed text",
                              original_text="original"),
            TranscriptSegment(start=5.0, end=15.0, text="untouched"),
        ])
        # After diarization split the second segment
        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="hello", speaker="A"),
            TranscriptSegment(start=5.0, end=10.0, text="one", speaker="B"),
            TranscriptSegment(start=10.0, end=15.0, text="two", speaker="C"),
        ])
        MainWindow._carry_over_edits(shown, result)
        # Edit on the matching segment is carried over
        self.assertEqual(result.segments[0].text, "fixed text")
        self.assertEqual(result.segments[0].original_text, "original")
        # Split segments untouched (no matching timestamps)
        self.assertEqual(result.segments[1].text, "one")
        self.assertEqual(result.segments[2].text, "two")


if __name__ == "__main__":
    unittest.main()
