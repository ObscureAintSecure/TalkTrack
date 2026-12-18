"""Import an existing audio or video file as a recording (#165).

The pipeline (`import_audio_file`) has no Qt in it; `ImportWorker` runs it off
the GUI thread, since copying a long file and converting it with FFmpeg can
take a while.
"""
import logging
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

from app.utils.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)

# What the file dialog offers. Anything libsndfile cannot read goes through
# FFmpeg, so the list is a convenience, not a constraint.
FILE_FILTER = (
    "Audio and video (*.mp3 *.wav *.m4a *.flac *.ogg *.opus *.aac *.wma "
    "*.aiff *.mp4 *.mkv *.mov *.webm);;All files (*)"
)


class AudioImportError(Exception):
    """An import that failed for a reason worth showing to the user."""


def import_audio_file(source, recordings_dir, cancelled=lambda: False, now=None):
    """Copy or convert `source` into a new recording directory.

    The original is left where it is. Files libsndfile reads (WAV, MP3, FLAC,
    OGG) are copied as they are, since playback and diarization read recording
    audio through it; anything else is converted to MP3 with FFmpeg.

    The directory is built under a temporary name and renamed when complete,
    so a partial import is never listed or salvaged as a crashed recording.

    Returns the recording's metadata, as written to metadata.json.
    Raises AudioImportError.
    """
    source = Path(source)
    recordings_dir = Path(recordings_dir)
    if not source.is_file():
        raise AudioImportError(f"File not found: {source}")

    recordings_dir.mkdir(parents=True, exist_ok=True)
    work_dir = recordings_dir / f".importing_{uuid.uuid4().hex[:8]}"
    work_dir.mkdir()
    try:
        if _readable_duration(source) is not None:
            suffix = source.suffix.lower() or ".wav"
            part = work_dir / f"combined_audio.part{suffix}"
            shutil.copyfile(source, part)
        else:
            suffix = ".mp3"
            part = work_dir / f"combined_audio.part{suffix}"
            _convert_to_mp3(source, part, cancelled)
        if cancelled():
            raise AudioImportError("Import cancelled.")

        duration = _readable_duration(part)
        if duration is None:
            raise AudioImportError(f"No audio could be read from {source.name}.")
        audio_name = f"combined_audio{suffix}"
        os.replace(part, work_dir / audio_name)

        now = now or datetime.now()
        stamp = now.strftime("%Y%m%d_%H%M%S")
        attempt = 1
        while True:
            recording_id = stamp if attempt == 1 else f"{stamp}_{attempt}"
            final_dir = recordings_dir / f"recording_{recording_id}"
            metadata = {
                "id": recording_id,
                "directory": str(final_dir),
                "name": source.stem,
                "started_at": now.isoformat(),
                "stopped_at": now.isoformat(),
                "duration": duration,
                "audio_files": {"combined": str(final_dir / audio_name)},
                "imported": True,
                "source_file": source.name,
            }
            if not final_dir.exists():
                atomic_write_json(work_dir / "metadata.json", metadata, indent=2)
                try:
                    os.rename(work_dir, final_dir)
                    return metadata
                except FileExistsError:
                    pass  # another import took the name meanwhile
            attempt += 1
    except BaseException:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise


def _readable_duration(path):
    """Seconds of audio if libsndfile reads the file and it has any, else None."""
    import soundfile as sf
    try:
        info = sf.info(str(path))
    except Exception:
        return None
    return float(info.duration) if info.frames > 0 else None


def _convert_to_mp3(source, dest, cancelled):
    """Convert `source` (audio or video) to an MP3 at `dest` with FFmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AudioImportError(
            f"{Path(source).name} is in a format that needs FFmpeg to import, and "
            "FFmpeg was not found. Install it (see Help > System Status), or "
            "convert the file to MP3 or WAV first."
        )
    process = subprocess.Popen(
        [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(source),
         "-vn", "-codec:a", "libmp3lame", "-qscale:a", "2", str(dest)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    # Polled, not waited on: a long file takes minutes and closing the app
    # must be able to stop it.
    while process.poll() is None:
        if cancelled():
            process.kill()
            process.communicate()
            raise AudioImportError("Import cancelled.")
        time.sleep(0.2)
    _out, err = process.communicate()
    if process.returncode != 0:
        reason = (err or b"").decode("utf-8", "replace").strip().splitlines()
        raise AudioImportError(
            f"FFmpeg could not convert {Path(source).name}"
            + (f": {reason[-1]}" if reason else ".")
        )


class ImportWorker(QThread):
    """Imports files one after another; each reports its own result."""

    progress = pyqtSignal(str)
    imported = pyqtSignal(dict)       # the new recording's metadata
    failed = pyqtSignal(str, str)     # source path, reason

    def __init__(self, sources, recordings_dir):
        super().__init__()
        self._sources = list(sources)
        self._recordings_dir = recordings_dir
        self._cancel_requested = False

    def cancel(self):
        self._cancel_requested = True

    def run(self):
        total = len(self._sources)
        for number, source in enumerate(self._sources, start=1):
            if self._cancel_requested:
                return
            name = Path(source).name
            self.progress.emit(
                f"Importing {name}..." if total == 1
                else f"Importing {name} ({number} of {total})..."
            )
            try:
                metadata = import_audio_file(
                    source, self._recordings_dir,
                    cancelled=lambda: self._cancel_requested,
                )
            except Exception as e:
                if not isinstance(e, AudioImportError):
                    logger.exception("Import of %s failed", source)
                self.failed.emit(source, str(e))
                continue
            self.imported.emit(metadata)
