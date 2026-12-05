import logging
import threading
from dataclasses import dataclass
from PyQt6.QtCore import QThread, pyqtSignal

from app.transcription.transcriber import TranscriptResult, TranscriptSegment

logger = logging.getLogger(__name__)

# Loaded pyannote pipelines keyed by (HF token, resolved device). from_pretrained
# costs many seconds; the pipeline stays resident between recordings by design.
# A CPU pipeline and a CUDA pipeline are distinct objects, hence the device in the key.
_PIPELINE_CACHE = {}
_PIPELINE_CACHE_LOCK = threading.Lock()


def _resolve_device(device):
    """Map a requested device to one torch can actually use, else 'cpu'.

    pyannote uses fp32, so there is no pre-Volta float16 concern here (unlike
    CTranslate2 in the transcriber). CUDA just needs to be available.
    """
    if device == "cuda":
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
        except Exception:
            pass
    return "cpu"


def _is_oom(exc):
    """True for a CUDA out-of-memory failure, which is retryable on the CPU.

    Matched by message as well as by type: allocation failures also surface
    from cuDNN/cuBLAS as a plain RuntimeError.
    """
    try:
        import torch
        if isinstance(exc, torch.cuda.OutOfMemoryError):
            return True
    except Exception:
        pass
    return "out of memory" in str(exc).lower()


def _release_cuda_pipeline(hf_token):
    """Evict the cached CUDA pipeline and hand its VRAM back.

    Called after an OOM. Keeping it cached would mean re-trying CUDA, failing
    and falling back on every subsequent recording, while still holding the
    memory that caused the problem.
    """
    with _PIPELINE_CACHE_LOCK:
        _PIPELINE_CACHE.pop((hf_token, "cuda"), None)
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def _get_pipeline(hf_token, device="cpu"):
    """Return (pipeline, device_actually_used).

    The caller gets the resolved device back rather than re-deriving it, so a
    CUDA request that fell back to the CPU cannot be reported as running on
    the GPU.
    """
    resolved = _resolve_device(device)
    with _PIPELINE_CACHE_LOCK:
        key = (hf_token, resolved)
        if key in _PIPELINE_CACHE:
            return _PIPELINE_CACHE[key], resolved

        from pyannote.audio import Pipeline
        pipeline = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-community-1",
            token=hf_token,
        )
        from app.transcription import chunk_embeddings
        if not chunk_embeddings.install(pipeline):
            logger.info("Speaker embeddings: per-chunk pass unavailable, using pyannote's loop")
        if resolved == "cuda":
            import torch
            try:
                pipeline.to(torch.device("cuda"))
            except Exception:
                # Out of VRAM, or any other refusal to move. The pipeline may
                # be half-moved, so put it back and cache it as the CPU one --
                # never hand a partially-moved pipeline out under the CUDA key.
                logger.warning(
                    "Could not move diarization pipeline to CUDA; using CPU",
                    exc_info=True,
                )
                try:
                    pipeline.to(torch.device("cpu"))
                except Exception:
                    pass
                resolved = "cpu"
                key = (hf_token, resolved)

        _PIPELINE_CACHE[key] = pipeline
        return pipeline, resolved


@dataclass
class SpeakerSegment:
    start: float
    end: float
    speaker: str


_SPLIT_MIN_FRACTION = 0.20
_SPLIT_MIN_SECONDS = 1.0


def _maybe_split_segment(seg, speaker_segments):
    """Split a transcript segment if it straddles a speaker change (#100).

    Returns a list of (start, end, speaker, text) tuples, or None.

    Guards: each speaker >=20% AND >=1.0s of the segment, every piece
    keeps >=2 words, edited segments (original_text set) never split.
    """
    if seg.original_text:
        return None

    seg_duration = seg.end - seg.start
    if seg_duration <= 0:
        return None

    words = seg.text.split()
    if len(words) < 4:
        return None

    speaker_overlap = {}
    for spk_seg in speaker_segments:
        ov_start = max(seg.start, spk_seg.start)
        ov_end = min(seg.end, spk_seg.end)
        ov = max(0.0, ov_end - ov_start)
        if ov > 0:
            speaker_overlap[spk_seg.speaker] = (
                speaker_overlap.get(spk_seg.speaker, 0.0) + ov
            )

    significant = [
        (spk, ov) for spk, ov in speaker_overlap.items()
        if ov / seg_duration >= _SPLIT_MIN_FRACTION and ov >= _SPLIT_MIN_SECONDS
    ]
    if len(significant) < 2:
        return None

    significant.sort(key=lambda x: -x[1])
    spk_a, spk_b = significant[0][0], significant[1][0]

    a_intervals = [
        (max(seg.start, s.start), min(seg.end, s.end))
        for s in speaker_segments if s.speaker == spk_a
        and max(seg.start, s.start) < min(seg.end, s.end)
    ]
    b_intervals = [
        (max(seg.start, s.start), min(seg.end, s.end))
        for s in speaker_segments if s.speaker == spk_b
        and max(seg.start, s.start) < min(seg.end, s.end)
    ]
    if not a_intervals or not b_intervals:
        return None

    a_center = sum(s + e for s, e in a_intervals) / (2 * len(a_intervals))
    b_center = sum(s + e for s, e in b_intervals) / (2 * len(b_intervals))

    if a_center > b_center:
        spk_a, spk_b = spk_b, spk_a
        a_intervals, b_intervals = b_intervals, a_intervals

    a_end = max(e for _, e in a_intervals)
    b_start = min(s for s, _ in b_intervals)
    split_time = (a_end + b_start) / 2.0
    split_time = max(seg.start + 0.01, min(split_time, seg.end - 0.01))

    fraction = (split_time - seg.start) / seg_duration
    split_idx = round(fraction * len(words))
    split_idx = max(2, min(len(words) - 2, split_idx))

    return [
        (seg.start, split_time, spk_a, " ".join(words[:split_idx])),
        (split_time, seg.end, spk_b, " ".join(words[split_idx:])),
    ]


class DiarizationWorker(QThread):
    """Runs speaker diarization in a background thread using pyannote.audio."""

    progress = pyqtSignal(str)
    finished = pyqtSignal(TranscriptResult)
    error = pyqtSignal(str)

    def __init__(self, audio_path, transcript_result, hf_token="",
                 min_speakers=None, max_speakers=None, device="cpu",
                 mic_audio_path=None, system_audio_path=None):
        super().__init__()
        self.audio_path = audio_path
        self.transcript_result = transcript_result
        self.hf_token = hf_token
        self.min_speakers = min_speakers
        self.max_speakers = max_speakers
        self.device = device
        self.mic_audio_path = mic_audio_path
        self.system_audio_path = system_audio_path
        # {label: centroid vector}, set on success; read by MainWindow for
        # voice profiles (#128).
        self.speaker_embeddings = {}

    def run(self):
        try:
            self.progress.emit("Loading speaker diarization model...")

            if not self.hf_token:
                self.error.emit(
                    "HuggingFace token required for pyannote.audio. "
                    "Get one at https://huggingface.co/settings/tokens and "
                    "accept the model terms at "
                    "https://huggingface.co/pyannote/speaker-diarization-community-1"
                )
                return

            # When both tracks exist, label You/Remote first and run pyannote
            # on the system track only (#123). The combined mix has mic bleed
            # that makes pyannote invent extra speakers.
            has_separate_tracks = bool(
                self.mic_audio_path and self.system_audio_path
            )
            if has_separate_tracks:
                self.progress.emit("Labeling local vs remote speakers...")
                simple = SimpleDiarizer(self.mic_audio_path, self.system_audio_path)
                simple.diarize(self.transcript_result)

            pipeline, device_used = _get_pipeline(self.hf_token, self.device)
            if device_used == "cuda":
                self.progress.emit("Running speaker diarization on GPU...")
            # The CPU pipeline is shared by the "cpu" and "intel_gpu" settings,
            # so the accelerator is set (or cleared) on every run.
            from app.transcription import chunk_embeddings
            trunk = self._intel_gpu_trunk(pipeline) if self.device == "intel_gpu" else None
            chunk_embeddings.set_accelerator(pipeline, trunk)

            self.progress.emit("Loading audio for diarization...")

            # Pre-load audio via soundfile to avoid torchcodec dependency.
            # pyannote 4.0 accepts {"waveform": tensor, "sample_rate": int}.
            import soundfile as sf
            import torch

            # Feed pyannote the system track when available (#123) — the
            # combined mix has mic bleed that inflates the speaker count.
            diarize_path = self.system_audio_path if has_separate_tracks else self.audio_path
            audio_data, sample_rate = sf.read(diarize_path, dtype="float32")
            if audio_data.ndim == 1:
                waveform = torch.from_numpy(audio_data).unsqueeze(0)
            else:
                waveform = torch.from_numpy(audio_data.T)
            audio_input = {"waveform": waveform, "sample_rate": sample_rate}

            self.progress.emit(
                "Running speaker diarization (Intel GPU)..." if trunk is not None
                else "Running speaker diarization..."
            )

            diarization_params = {}
            if self.min_speakers is not None:
                diarization_params["min_speakers"] = self.min_speakers
            if self.max_speakers is not None:
                diarization_params["max_speakers"] = self.max_speakers

            try:
                result = pipeline(audio_input, **diarization_params)
            except Exception as exc:
                # Only OOM is retryable. Anything else is a real failure and
                # must surface rather than be masked by a silent CPU rerun.
                if device_used != "cuda" or not _is_oom(exc):
                    raise
                logger.warning("Diarization hit CUDA OOM; retrying on CPU")
                self.progress.emit(
                    "GPU out of memory - retrying speaker diarization on CPU..."
                )
                _release_cuda_pipeline(self.hf_token)
                pipeline, device_used = _get_pipeline(self.hf_token, "cpu")
                result = pipeline(audio_input, **diarization_params)

            if trunk is not None and trunk.error is not None:
                # chunk_embeddings already finished the run on the CPU. Evict the
                # trunk so the next recording rebuilds it instead of reusing it.
                from app.transcription import openvino_embeddings
                openvino_embeddings.release_trunks()
                self.progress.emit(
                    f"Intel GPU failed during speaker diarization ({trunk.error}) "
                    "- finished on the CPU."
                )

            # pyannote 4.0 returns DiarizeOutput; extract the Annotation
            if hasattr(result, "speaker_diarization"):
                diarization = result.speaker_diarization
            else:
                diarization = result  # fallback for older versions

            # Best-effort: missing centroids only disable voice matching.
            try:
                from app.transcription.voice_profiles import speaker_embeddings_by_label
                self.speaker_embeddings = speaker_embeddings_by_label(result, diarization)
            except Exception:
                logger.warning("Could not read speaker embeddings", exc_info=True)
                self.speaker_embeddings = {}

            # Extract speaker segments
            speaker_segments = []
            for turn, _, speaker in diarization.itertracks(yield_label=True):
                speaker_segments.append(SpeakerSegment(
                    start=turn.start,
                    end=turn.end,
                    speaker=speaker,
                ))

            self.progress.emit("Mapping speakers to transcript...")

            # With separate tracks, only relabel Remote segments (#123).
            # "You" labels from the SimpleDiarizer pre-pass are preserved.
            result = self._merge_diarization_with_transcript(
                self.transcript_result, speaker_segments,
                remote_only=has_separate_tracks,
            )

            self.progress.emit("Speaker diarization complete.")
            self.finished.emit(result)

        except ImportError:
            self.error.emit(
                "pyannote.audio is not installed. "
                "Run: pip install pyannote.audio"
            )
        except Exception as e:
            self.error.emit(f"Diarization failed: {e}")

    def _intel_gpu_trunk(self, pipeline):
        """The embedding network compiled for the Intel GPU, or None for the CPU (#135).

        Any failure keeps the CPU, as transcription does (#131): a missing
        package or a driver problem must not cost the user their speakers.
        """
        from app.transcription import chunk_embeddings
        if not chunk_embeddings.supports(pipeline):
            return None
        try:
            from app.transcription import openvino_embeddings
            return openvino_embeddings.get_trunk(pipeline, progress=self.progress.emit)
        except Exception as e:
            logger.warning("Speaker embeddings on the Intel GPU unavailable, using CPU",
                           exc_info=True)
            self.progress.emit(
                f"Intel GPU unavailable for speaker diarization ({e}) - using the CPU."
            )
            return None

    def _merge_diarization_with_transcript(self, transcript, speaker_segments,
                                              remote_only=False):
        """Assign speaker labels to transcript segments based on overlap.

        When remote_only is True (#123), segments already labeled "You" by the
        SimpleDiarizer pre-pass are preserved. Only "Remote" segments get
        pyannote speaker IDs; unmatched ones keep "Remote".

        Segments that straddle a speaker change are split at the boundary
        (#100), subject to conservative guards.
        """
        new_segments = []
        for seg in transcript.segments:
            if remote_only and seg.speaker == "You":
                new_segments.append(seg)
                continue

            split = _maybe_split_segment(seg, speaker_segments)
            if split:
                for start, end, speaker, text in split:
                    new_segments.append(TranscriptSegment(
                        start=start, end=end, text=text, speaker=speaker,
                        confidence=seg.confidence,
                    ))
                continue

            best_speaker = seg.speaker if remote_only else "Unknown"
            best_overlap = 0.0
            for spk_seg in speaker_segments:
                overlap = max(0, min(seg.end, spk_seg.end) - max(seg.start, spk_seg.start))
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_speaker = spk_seg.speaker
            seg.speaker = best_speaker
            new_segments.append(seg)

        transcript.segments = new_segments
        return transcript


class SimpleDiarizer:
    """Simple diarization using mic vs system audio channel separation.

    Falls back to this when pyannote is not available.
    Uses the separate mic and system audio tracks to determine
    if the local user or a remote participant is speaking.
    """

    def __init__(self, mic_audio_path, system_audio_path):
        self.mic_audio_path = mic_audio_path
        self.system_audio_path = system_audio_path

    def diarize(self, transcript):
        """Assign 'You' or 'Remote' labels based on audio energy in each channel."""
        import numpy as np
        import soundfile as sf

        mic_data = None
        sys_data = None

        if self.mic_audio_path:
            mic_data, mic_sr = sf.read(self.mic_audio_path)
            if mic_data.ndim > 1:
                mic_data = mic_data.mean(axis=1)

        if self.system_audio_path:
            sys_data, sys_sr = sf.read(self.system_audio_path)
            if sys_data.ndim > 1:
                sys_data = sys_data.mean(axis=1)

        if mic_data is None and sys_data is None:
            return transcript

        def _window_rms(data, rate, start_s, end_s):
            # Each track is indexed with its OWN sample rate — mic and system
            # can legitimately be recorded at different rates.
            start = int(start_s * rate)
            end = min(int(end_s * rate), len(data))
            if start >= len(data):
                return 0.0
            chunk = data[start:end]
            return float(np.sqrt(np.mean(chunk ** 2))) if len(chunk) > 0 else 0.0

        for seg in transcript.segments:
            mic_energy = 0.0
            sys_energy = 0.0

            if mic_data is not None:
                mic_energy = _window_rms(mic_data, mic_sr, seg.start, seg.end)

            if sys_data is not None:
                sys_energy = _window_rms(sys_data, sys_sr, seg.start, seg.end)

            if mic_energy > sys_energy * 1.5:
                seg.speaker = "You"
            elif sys_energy > mic_energy * 1.5:
                seg.speaker = "Remote"
            else:
                seg.speaker = "You" if mic_energy >= sys_energy else "Remote"

        return transcript


class SimpleDiarizeWorker(QThread):
    """Runs SimpleDiarizer off the GUI thread.

    Reading both full WAVs plus per-segment RMS freezes the UI for seconds
    on long recordings when run inline.
    """

    finished = pyqtSignal(TranscriptResult)
    error = pyqtSignal(str)

    def __init__(self, mic_audio_path, system_audio_path, transcript_result):
        super().__init__()
        self.mic_audio_path = mic_audio_path
        self.system_audio_path = system_audio_path
        self.transcript_result = transcript_result

    def run(self):
        try:
            diarizer = SimpleDiarizer(self.mic_audio_path, self.system_audio_path)
            result = diarizer.diarize(self.transcript_result)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(f"Simple diarization failed: {e}")
