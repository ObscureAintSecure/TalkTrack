"""Importing an existing audio file as a recording (#165)."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

from app.recording import audio_import
from app.recording.audio_import import AudioImportError, import_audio_file


def _write_wav(path, seconds=2.0, rate=16000):
    sf.write(str(path), np.zeros(int(seconds * rate), dtype="float32"), rate)
    return path


class _Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.sources = root / "sources"
        self.sources.mkdir()
        self.recordings = root / "recordings"

    def _dirs(self):
        return sorted(p.name for p in self.recordings.iterdir()) if self.recordings.exists() else []


class TestImportReadableFile(_Case):

    def test_becomes_a_normal_recording(self):
        source = _write_wav(self.sources / "Budget review.wav")
        meta = import_audio_file(source, self.recordings, now=datetime(2026, 12, 18, 9, 30, 5))

        directory = Path(meta["directory"])
        self.assertEqual(directory, self.recordings / "recording_20261218_093005")
        audio = Path(meta["audio_files"]["combined"])
        self.assertEqual(audio, directory / "combined_audio.wav")
        self.assertEqual(audio.read_bytes(), source.read_bytes())
        self.assertEqual(meta["name"], "Budget review")
        self.assertEqual(meta["id"], "20261218_093005")
        self.assertEqual(meta["started_at"], "2026-12-18T09:30:05")
        self.assertAlmostEqual(meta["duration"], 2.0, places=2)
        self.assertTrue(meta["imported"])
        self.assertEqual(meta["source_file"], "Budget review.wav")
        self.assertEqual(json.loads((directory / "metadata.json").read_text("utf-8")), meta)

    def test_original_is_left_in_place(self):
        source = _write_wav(self.sources / "a.wav")
        import_audio_file(source, self.recordings)
        self.assertTrue(source.exists())

    def test_no_temporary_directory_is_left(self):
        import_audio_file(_write_wav(self.sources / "a.wav"), self.recordings)
        self.assertEqual(len(self._dirs()), 1)
        self.assertTrue(self._dirs()[0].startswith("recording_"))

    def test_two_imports_in_the_same_second_do_not_collide(self):
        now = datetime(2026, 12, 18, 9, 30, 5)
        a = import_audio_file(_write_wav(self.sources / "a.wav"), self.recordings, now=now)
        b = import_audio_file(_write_wav(self.sources / "b.wav"), self.recordings, now=now)
        self.assertNotEqual(a["directory"], b["directory"])
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len(self._dirs()), 2)

    def test_the_recordings_list_shows_it_and_salvage_leaves_it(self):
        from app.ui.recordings_list import salvage_orphaned_recordings
        import_audio_file(_write_wav(self.sources / "a.wav"), self.recordings)
        self.assertEqual(salvage_orphaned_recordings(self.recordings, min_age_seconds=0), [])


class TestImportFailures(_Case):

    def test_missing_file(self):
        with self.assertRaises(AudioImportError):
            import_audio_file(self.sources / "nope.mp3", self.recordings)
        self.assertEqual(self._dirs(), [])

    def test_unreadable_format_without_ffmpeg_says_so(self):
        source = self.sources / "call.m4a"
        source.write_bytes(b"not audio libsndfile can read")
        with patch.object(audio_import.shutil, "which", return_value=None):
            with self.assertRaises(AudioImportError) as ctx:
                import_audio_file(source, self.recordings)
        self.assertIn("FFmpeg", str(ctx.exception))
        self.assertEqual(self._dirs(), [])

    def test_failed_conversion_leaves_nothing_behind(self):
        source = self.sources / "call.m4a"
        source.write_bytes(b"junk")
        with patch.object(audio_import, "_convert_to_mp3",
                          side_effect=AudioImportError("FFmpeg could not read it")):
            with self.assertRaises(AudioImportError):
                import_audio_file(source, self.recordings)
        self.assertEqual(self._dirs(), [])

    def test_conversion_that_produces_no_audio_is_an_error(self):
        source = self.sources / "call.m4a"
        source.write_bytes(b"junk")
        with patch.object(audio_import, "_convert_to_mp3",
                          side_effect=lambda src, dest, cancelled: Path(dest).write_bytes(b"")):
            with self.assertRaises(AudioImportError):
                import_audio_file(source, self.recordings)
        self.assertEqual(self._dirs(), [])


class TestImportConvertedFile(_Case):

    def test_other_formats_are_converted_to_mp3(self):
        source = self.sources / "Standup.m4a"
        source.write_bytes(b"not audio libsndfile can read")
        converted_from = []

        def fake_convert(src, dest, cancelled):
            converted_from.append(Path(src))
            _write_wav(Path(dest), seconds=3.0)  # libsndfile sniffs content, not the name

        with patch.object(audio_import, "_convert_to_mp3", side_effect=fake_convert):
            meta = import_audio_file(source, self.recordings)

        self.assertEqual(converted_from, [source])
        audio = Path(meta["audio_files"]["combined"])
        self.assertEqual(audio.name, "combined_audio.mp3")
        self.assertTrue(audio.exists())
        self.assertAlmostEqual(meta["duration"], 3.0, places=2)
        self.assertEqual(meta["name"], "Standup")


class TestFfmpegConversion(unittest.TestCase):

    def _process(self, polls, returncode=0):
        process = MagicMock()
        process.poll.side_effect = polls
        process.returncode = returncode
        process.communicate.return_value = (b"", b"Invalid data found")
        return process

    def test_runs_ffmpeg_audio_only(self):
        process = self._process([0])
        with patch.object(audio_import.shutil, "which", return_value="ffmpeg"), \
                patch.object(audio_import.subprocess, "Popen", return_value=process) as popen:
            audio_import._convert_to_mp3("in.mp4", "out.mp3", lambda: False)
        cmd = popen.call_args[0][0]
        self.assertIn("-vn", cmd)
        self.assertEqual(cmd[-1], "out.mp3")
        self.assertIn("in.mp4", cmd)

    def test_nonzero_exit_reports_ffmpegs_reason(self):
        process = self._process([1], returncode=1)
        with patch.object(audio_import.shutil, "which", return_value="ffmpeg"), \
                patch.object(audio_import.subprocess, "Popen", return_value=process):
            with self.assertRaises(AudioImportError) as ctx:
                audio_import._convert_to_mp3("in.mp4", "out.mp3", lambda: False)
        self.assertIn("Invalid data found", str(ctx.exception))

    def test_cancel_kills_ffmpeg(self):
        process = self._process([None, None, None])
        with patch.object(audio_import.shutil, "which", return_value="ffmpeg"), \
                patch.object(audio_import.subprocess, "Popen", return_value=process), \
                patch.object(audio_import.time, "sleep"):
            with self.assertRaises(AudioImportError):
                audio_import._convert_to_mp3("in.mp4", "out.mp3", lambda: True)
        process.kill.assert_called_once()


class TestImportWorker(unittest.TestCase):

    def _run(self, sources, results):
        from app.recording.audio_import import ImportWorker
        stub = MagicMock()
        stub._sources = sources
        stub._recordings_dir = "D:/rec"
        stub._cancel_requested = False
        with patch.object(audio_import, "import_audio_file", side_effect=results) as imp:
            ImportWorker.run(stub)
        return stub, imp

    def test_each_file_reports_its_own_result(self):
        good = {"directory": "D:/rec/recording_1"}
        stub, imp = self._run(["a.mp3", "bad.xyz", "c.mp3"],
                              [good, AudioImportError("nope"), good])
        self.assertEqual(imp.call_count, 3)
        self.assertEqual(stub.imported.emit.call_count, 2)
        stub.failed.emit.assert_called_once_with("bad.xyz", "nope")

    def test_unexpected_errors_do_not_stop_the_batch(self):
        good = {"directory": "D:/rec/recording_1"}
        stub, _ = self._run(["a.mp3", "b.mp3"], [OSError("disk full"), good])
        stub.failed.emit.assert_called_once_with("a.mp3", "disk full")
        stub.imported.emit.assert_called_once_with(good)

    def test_cancel_stops_before_the_next_file(self):
        from app.recording.audio_import import ImportWorker
        stub = MagicMock()
        stub._sources = ["a.mp3", "b.mp3"]
        stub._cancel_requested = True
        with patch.object(audio_import, "import_audio_file") as imp:
            ImportWorker.run(stub)
        imp.assert_not_called()


class TestMainWindowImport(unittest.TestCase):

    def _stub(self, idle=True):
        from app.recording.recorder import RecordingState
        stub = MagicMock()
        stub._import_shown = False
        stub._import_failures = []
        stub.recorder.state = RecordingState.IDLE if idle else RecordingState.RECORDING
        return stub

    META = {"directory": "D:/rec/recording_1", "name": "Standup",
            "audio_files": {"combined": "D:/rec/recording_1/combined_audio.mp3"}}

    def test_first_imported_file_is_shown_and_transcribed(self):
        from app.main_window import MainWindow
        stub = self._stub()
        MainWindow._on_audio_imported(stub, self.META)
        stub.recordings_list.refresh.assert_called_once()
        stub._on_recording_selected.assert_called_once_with(self.META)
        stub._start_transcription.assert_called_once_with(
            "D:/rec/recording_1/combined_audio.mp3", self.META
        )

    def test_later_files_are_queued_without_taking_over_the_view(self):
        from app.main_window import MainWindow
        stub = self._stub()
        stub._import_shown = True
        MainWindow._on_audio_imported(stub, self.META)
        stub._on_recording_selected.assert_not_called()
        stub._start_transcription.assert_called_once()

    def test_view_is_left_alone_while_recording(self):
        from app.main_window import MainWindow
        stub = self._stub(idle=False)
        MainWindow._on_audio_imported(stub, self.META)
        stub._on_recording_selected.assert_not_called()
        stub._start_transcription.assert_called_once()

    def test_start_refuses_a_second_import(self):
        from app import main_window
        stub = self._stub()
        stub._import_worker.isRunning.return_value = True
        with patch.object(main_window, "ImportWorker") as worker:
            main_window.MainWindow._start_import(stub, ["a.mp3"])
        worker.assert_not_called()

    def test_start_runs_a_worker_for_the_files(self):
        from app import main_window
        stub = self._stub()
        stub._import_worker = None
        stub.config.get.return_value = "D:/rec"
        with patch.object(main_window, "ImportWorker") as worker:
            main_window.MainWindow._start_import(stub, ["a.mp3", "b.mp4"])
        worker.assert_called_once_with(["a.mp3", "b.mp4"], "D:/rec")
        worker.return_value.start.assert_called_once()

    def test_failures_are_reported_together_when_done(self):
        from app import main_window
        stub = self._stub()
        stub._import_failures = [("C:/x/bad.xyz", "needs FFmpeg")]
        stub._is_hidden_to_tray.return_value = False
        with patch.object(main_window.QMessageBox, "warning") as warning:
            main_window.MainWindow._on_import_done(stub)
        text = warning.call_args[0][2]
        self.assertIn("bad.xyz", text)
        self.assertIn("needs FFmpeg", text)

    def test_failures_while_hidden_flag_the_tray_instead(self):
        from app import main_window
        stub = self._stub()
        stub._import_failures = [("bad.xyz", "nope")]
        stub._is_hidden_to_tray.return_value = True
        with patch.object(main_window.QMessageBox, "warning") as warning:
            main_window.MainWindow._on_import_done(stub)
        warning.assert_not_called()
        stub._flag_error_notification.assert_called_once()


if __name__ == "__main__":
    unittest.main()
