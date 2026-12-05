"""Tests for #123: diarize remote track only instead of combined mix.

When both mic and system tracks are available, DiarizationWorker:
1. Runs SimpleDiarizer first to label You/Remote by energy
2. Runs pyannote on system_audio only (no echo → fewer ghost speakers)
3. Only relabels Remote segments with pyannote speaker IDs
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

from app.transcription.transcriber import TranscriptResult, TranscriptSegment


class TestMergeDiarizationRemoteOnly(unittest.TestCase):
    """_merge_diarization_with_transcript(remote_only=True) skips 'You'."""

    def test_remote_only_preserves_you_segments(self):
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment

        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="my words", speaker="You"),
            TranscriptSegment(start=5.0, end=10.0, text="their words", speaker="Remote"),
            TranscriptSegment(start=10.0, end=15.0, text="me again", speaker="You"),
        ])
        speaker_segs = [
            SpeakerSegment(start=0.0, end=15.0, speaker="SPEAKER_00"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs, remote_only=True
        )
        self.assertEqual(result.segments[0].speaker, "You")
        self.assertEqual(result.segments[1].speaker, "SPEAKER_00")
        self.assertEqual(result.segments[2].speaker, "You")

    def test_remote_keeps_label_when_no_pyannote_overlap(self):
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment

        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="hello", speaker="Remote"),
        ])
        speaker_segs = [
            SpeakerSegment(start=20.0, end=25.0, speaker="SPEAKER_00"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs, remote_only=True
        )
        self.assertEqual(result.segments[0].speaker, "Remote")

    def test_multiple_remote_speakers_distinguished(self):
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment

        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="alice", speaker="Remote"),
            TranscriptSegment(start=5.0, end=10.0, text="me", speaker="You"),
            TranscriptSegment(start=10.0, end=15.0, text="bob", speaker="Remote"),
        ])
        speaker_segs = [
            SpeakerSegment(start=0.0, end=5.0, speaker="SPEAKER_00"),
            SpeakerSegment(start=10.0, end=15.0, speaker="SPEAKER_01"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs, remote_only=True
        )
        self.assertEqual(result.segments[0].speaker, "SPEAKER_00")
        self.assertEqual(result.segments[1].speaker, "You")
        self.assertEqual(result.segments[2].speaker, "SPEAKER_01")

    def test_default_mode_unchanged(self):
        """Without remote_only, all segments get pyannote labels (backward compat)."""
        from app.transcription.diarizer import DiarizationWorker, SpeakerSegment

        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=5.0, text="hello", speaker="You"),
        ])
        speaker_segs = [
            SpeakerSegment(start=0.0, end=5.0, speaker="SPEAKER_00"),
        ]
        DiarizationWorker._merge_diarization_with_transcript(
            None, result, speaker_segs
        )
        self.assertEqual(result.segments[0].speaker, "SPEAKER_00")


def _fake_torch(cuda_available=False):
    t = MagicMock()
    t.cuda.is_available.return_value = cuda_available
    t.device.side_effect = lambda d: f"device:{d}"
    return t


class TestWorkerUsesSystemTrack(unittest.TestCase):
    """When mic+system paths provided, pyannote runs on system audio only."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_wav(self, name, data, rate):
        path = self.dir / name
        sf.write(str(path), data, rate)
        return str(path)

    def _make_tracks(self):
        """Create mic (loud) and system (loud) tracks, 3s each at 16 kHz."""
        mic = np.zeros(16000 * 3, dtype=np.float32)
        mic[0:16000] = 0.8
        mic_path = self._write_wav("mic.wav", mic, 16000)

        system = np.zeros(16000 * 3, dtype=np.float32)
        system[16000:32000] = 0.8
        sys_path = self._write_wav("system.wav", system, 16000)
        return mic_path, sys_path

    def test_pyannote_receives_system_audio_not_combined(self):
        """Pipeline called with system track waveform."""
        from app.transcription.diarizer import DiarizationWorker

        mic_path, sys_path = self._make_tracks()

        stub = MagicMock(spec=DiarizationWorker)
        stub.audio_path = sys_path
        stub.mic_audio_path = mic_path
        stub.system_audio_path = sys_path
        stub.transcript_result = TranscriptResult(
            language="en", duration=3.0,
            segments=[
                TranscriptSegment(start=0.0, end=1.0, text="me"),
                TranscriptSegment(start=1.0, end=2.0, text="them"),
            ],
        )
        stub.hf_token = "tok"
        stub.min_speakers = None
        stub.max_speakers = None
        stub.device = "cpu"

        pipeline = MagicMock()
        diarize_result = MagicMock()
        diarize_result.speaker_diarization = MagicMock()
        diarize_result.speaker_diarization.itertracks.return_value = []
        pipeline.return_value = diarize_result

        torch_mod = _fake_torch()

        def fake_get_pipeline(token, device="cpu"):
            return pipeline, "cpu"

        # Capture what sf.read is called with
        read_calls = []
        real_sf_read = sf.read

        def tracking_read(path, **kw):
            read_calls.append(path)
            return real_sf_read(path, **kw)

        sf_mock = MagicMock()
        sf_mock.read = tracking_read

        with patch.dict(sys.modules, {"torch": torch_mod, "soundfile": sf_mock}):
            with patch("app.transcription.diarizer._get_pipeline",
                       side_effect=fake_get_pipeline):
                with patch("app.transcription.diarizer.SimpleDiarizer") as mock_sd:
                    mock_sd.return_value.diarize.return_value = stub.transcript_result
                    DiarizationWorker.run(stub)

        # SimpleDiarizer called with mic and system paths
        mock_sd.assert_called_once_with(mic_path, sys_path)
        mock_sd.return_value.diarize.assert_called_once()

        # sf.read called with system path for pyannote (not combined)
        self.assertIn(sys_path, read_calls)
        # Pipeline was called (pyannote ran)
        pipeline.assert_called_once()

    def test_simple_diarizer_labels_before_pyannote(self):
        """SimpleDiarizer You/Remote labels are set before pyannote merge."""
        mic_path, sys_path = self._make_tracks()
        segments = [
            TranscriptSegment(start=0.0, end=1.0, text="me"),
            TranscriptSegment(start=1.0, end=2.0, text="them"),
        ]
        result = TranscriptResult(language="en", duration=3.0, segments=segments)

        stub = MagicMock()
        stub.audio_path = sys_path
        stub.mic_audio_path = mic_path
        stub.system_audio_path = sys_path
        stub.transcript_result = result
        stub.hf_token = "tok"
        stub.min_speakers = None
        stub.max_speakers = None
        stub.device = "cpu"

        # Track the order: SimpleDiarizer sets speakers, then merge runs
        call_order = []

        class FakeSimpleDiarizer:
            def __init__(self, mic, sys):
                pass

            def diarize(self, transcript):
                for seg in transcript.segments:
                    seg.speaker = "You" if seg.text == "me" else "Remote"
                call_order.append("simple_diarize")
                return transcript

        from app.transcription.diarizer import SpeakerSegment

        def fake_merge(transcript, speaker_segs, remote_only=False):
            call_order.append(f"merge(remote_only={remote_only})")
            assert transcript.segments[0].speaker == "You"
            assert transcript.segments[1].speaker == "Remote"
            return transcript

        pipeline = MagicMock()
        diarize_result = MagicMock()
        diarize_result.speaker_diarization = MagicMock()
        diarize_result.speaker_diarization.itertracks.return_value = []
        pipeline.return_value = diarize_result

        torch_mod = _fake_torch()

        real_sf_read = sf.read
        sf_mock = MagicMock()
        sf_mock.read = lambda path, **kw: real_sf_read(path, **kw)

        from app.transcription.diarizer import DiarizationWorker

        stub._merge_diarization_with_transcript = fake_merge

        with patch.dict(sys.modules, {"torch": torch_mod, "soundfile": sf_mock}):
            with patch("app.transcription.diarizer._get_pipeline",
                       return_value=(pipeline, "cpu")):
                with patch("app.transcription.diarizer.SimpleDiarizer", FakeSimpleDiarizer):
                    DiarizationWorker.run(stub)

        self.assertEqual(call_order, ["simple_diarize", "merge(remote_only=True)"])

    def test_no_separate_tracks_uses_combined(self):
        """Without mic+system paths, falls back to current behavior."""
        from app.transcription.diarizer import DiarizationWorker

        combined = np.zeros(16000 * 3, dtype=np.float32)
        combined_path = self._write_wav("combined.wav", combined, 16000)

        stub = MagicMock(spec=DiarizationWorker)
        stub.audio_path = combined_path
        stub.mic_audio_path = None
        stub.system_audio_path = None
        stub.transcript_result = TranscriptResult(
            language="en", duration=3.0,
            segments=[TranscriptSegment(start=0.0, end=1.0, text="hi")],
        )
        stub.hf_token = "tok"
        stub.min_speakers = None
        stub.max_speakers = None
        stub.device = "cpu"

        pipeline = MagicMock()
        diarize_result = MagicMock()
        diarize_result.speaker_diarization = MagicMock()
        diarize_result.speaker_diarization.itertracks.return_value = []
        pipeline.return_value = diarize_result

        torch_mod = _fake_torch()
        real_sf_read = sf.read
        sf_mock = MagicMock()
        sf_mock.read = lambda path, **kw: real_sf_read(path, **kw)

        with patch.dict(sys.modules, {"torch": torch_mod, "soundfile": sf_mock}):
            with patch("app.transcription.diarizer._get_pipeline",
                       return_value=(pipeline, "cpu")):
                DiarizationWorker.run(stub)

        # SimpleDiarizer not called (no separate tracks)
        # Pipeline was called with combined audio
        pipeline.assert_called_once()
        stub.finished.emit.assert_called_once()


class TestMainWindowPassesTracks(unittest.TestCase):
    """MainWindow._start_diarization passes mic/system paths to the worker."""

    def test_diarization_worker_gets_track_paths(self):
        from app.transcription.diarizer import DiarizationWorker

        created_workers = []
        orig_init = DiarizationWorker.__init__

        def tracking_init(self, **kwargs):
            created_workers.append(kwargs)
            # Don't actually init QThread
            self.audio_path = kwargs.get("audio_path")
            self.mic_audio_path = kwargs.get("mic_audio_path")
            self.system_audio_path = kwargs.get("system_audio_path")

        session = {
            "audio_files": {
                "mic": "C:/rec/mic_audio.wav",
                "system": "C:/rec/system_audio.wav",
                "combined": "C:/rec/combined_audio.wav",
            }
        }

        stub = MagicMock()
        stub.config = MagicMock()
        stub.config.get.side_effect = lambda *keys: {
            ("diarization", "hf_token"): "tok",
            ("diarization", "min_speakers"): None,
            ("diarization", "max_speakers"): None,
            ("transcription", "device"): "cpu",
        }[keys]
        stub._diarization_worker = None
        stub._is_current_session.return_value = False
        stub.transcript_viewer = MagicMock()

        result = TranscriptResult(segments=[
            TranscriptSegment(start=0.0, end=1.0, text="hi"),
        ])

        with patch.object(DiarizationWorker, "__init__", tracking_init):
            with patch.object(DiarizationWorker, "start"):
                with patch.object(DiarizationWorker, "progress"):
                    with patch.object(DiarizationWorker, "finished"):
                        with patch.object(DiarizationWorker, "error"):
                            from app.main_window import MainWindow
                            MainWindow._start_diarization(stub, result, session)

        self.assertEqual(len(created_workers), 1)
        w = created_workers[0]
        self.assertEqual(w["mic_audio_path"], "C:/rec/mic_audio.wav")
        self.assertEqual(w["system_audio_path"], "C:/rec/system_audio.wav")


if __name__ == "__main__":
    unittest.main()
