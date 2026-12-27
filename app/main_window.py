import json
import logging
import sys
import time
import webbrowser
from pathlib import Path
from datetime import datetime

import sounddevice as sd

logger = logging.getLogger(__name__)

# System audio reconnects by itself; only this long without a stream is a loss.
DEVICE_LOSS_GRACE_SECONDS = 5.0

# Seconds "What's new" waits for the startup health check before showing anyway.
WHATS_NEW_MAX_WAITS = 30

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
    QTabWidget, QMenuBar, QStatusBar, QMessageBox, QLabel, QFileDialog,
    QApplication
)
from PyQt6.QtCore import Qt, QTimer, QEvent, QThread, pyqtSignal
from PyQt6.QtGui import QAction

from app.utils.atomic_io import atomic_write_json, atomic_write_text
from app.utils.config import Config
from app.recording.audio_capture import LoopbackStream
from app.recording.output_switching import default_output_name
from app.recording.process_audio_capture import ProcessAudioCapture
from app.recording.mic_monitor import MicMonitor
from app.recording.recorder import Recorder, RecordingState
from app.recording.audio_import import ImportWorker, FILE_FILTER as IMPORT_FILE_FILTER
from app.recording.meeting_end import (
    MeetingEndWatcher, meeting_apps_using_mic, read_mic_usage,
)
from app.transcription.transcriber import TranscriptionWorker, TranscriptResult
from app.transcription.diarizer import DiarizationWorker, SimpleDiarizeWorker
from app.transcription import voice_profiles
from app.transcription.live_transcriber import LiveTranscriptionWorker
from app.ui.recording_controls import RecordingControls
from app.ui.meters_panel import MetersPanel
from app.ui.source_selector import SourceSelector
from app.ui.transcript_viewer import TranscriptViewer
from app.ui.notes_panel import NotesPanel
from app.ui.recordings_list import RecordingsList
from app.ui.collapsible_section import CollapsibleSection
from app.ui.settings_dialog import SettingsDialog
from app.ui.status_panel import SystemStatusDialog
from app.ui.tray_icon import TrayIcon
from app.ui.recording_header import RecordingHeader
from app.ui.waveform_display import WaveformDisplay
from app.ui.about_dialog import AboutDialog, BMAC_URL
from app.ui.whats_new_dialog import WhatsNewDialog
from app import whats_new
from app.ui.summary_panel import SummaryPanel
from app.ui.action_items_panel import ActionItemsPanel
from app.ui.chat_panel import ChatPanel
from app.ai.chat import build_chat_context


class SummarizeWorker(QThread):
    """Generates a recording's summary, then its action items."""

    summary_ready = pyqtSignal(str)
    actions_ready = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, get_provider, segments, speaker_names, notes="", instruction=""):
        super().__init__()
        # The provider is created in run(), in this thread: loading its SDK
        # takes seconds and used to freeze the window on Generate (#166).
        self._get_provider = get_provider
        self._segments = segments
        self._names = speaker_names
        self._notes = notes
        self._instruction = instruction

    def run(self):
        from app.ai.summarizer import (
            build_summary_prompt, build_action_items_prompt, parse_action_items,
        )
        try:
            provider = self._get_provider()
            if provider is None:
                raise RuntimeError("AI provider not configured.")
            max_chars = provider.max_context_chars
            summary_prompt = build_summary_prompt(
                self._segments, self._names, self._notes, self._instruction,
                max_transcript_chars=max_chars,
            )
            self.summary_ready.emit(provider.complete(summary_prompt))

            actions_prompt = build_action_items_prompt(
                self._segments, self._names, self._notes, self._instruction,
                max_transcript_chars=max_chars,
            )
            self.actions_ready.emit(parse_action_items(provider.complete(actions_prompt)))
        except Exception as e:
            self.error.emit(str(e))


class MainWindow(QMainWindow):
    _startup_status_ready = pyqtSignal(bool)  # True = show system status dialog

    def __init__(self):
        super().__init__()
        self._startup_status_ready.connect(self._on_startup_status_ready)
        self.config = Config()
        self.recorder = Recorder(self.config)
        self._current_session = None
        self._transcription_worker = None
        self._diarization_worker = None
        self._simple_diarize_worker = None
        self._summarize_worker = None
        self._pending_transcriptions = []
        # LiveTranscriptionWorker per recording directory, from recording start
        # until its transcription job takes it (#139).
        self._live_workers = {}
        self._closing = False
        # What's new waits for the other startup dialogs (#169).
        self._startup_checks_done = False
        self._whats_new_waits = 0
        self._loading_message = None  # status text while a recording opens
        self._import_worker = None
        self._import_shown = False  # this batch's first recording was opened
        self._import_failures = []  # (source path, reason) for this batch
        self._chat_provider_cache = None  # (AI settings, provider)
        self._silent_capture_warned = False
        self._writer_error_warned = False
        self._device_loss_warned = False
        self._system_down_since = None  # monotonic time system audio went down
        self._mic_muted = False
        self._manual_muted = False
        self._windows_mic_muted = False
        self._pending_gain = None  # holds latest slider value awaiting debounced save
        self._gain_save_timer = QTimer(self)
        self._gain_save_timer.setSingleShot(True)
        self._gain_save_timer.timeout.connect(self._flush_gain_to_config)
        self._mic_mute_timer = QTimer(self)
        self._mic_mute_timer.setInterval(1000)
        self._mic_mute_timer.timeout.connect(self._poll_windows_mic_mute)

        # Auto-record threshold: require sustained app activity before
        # actually starting recording, so brief blips (Teams chime, a
        # single notification sound) don't kick off a session that then
        # silence-stops. Timer started on apps_became_active, rechecks
        # state on fire.
        self._auto_record_timer = QTimer(self)
        self._auto_record_timer.setSingleShot(True)
        self._auto_record_timer.timeout.connect(self._on_auto_record_timer_fired)

        # Meeting-end prompt: while recording, watch which meeting apps hold
        # the microphone; when they all let go, ask whether to stop.
        self._meeting_end_watcher = None
        self._meeting_end_dialog = None
        self._meeting_end_timer = QTimer(self)
        self._meeting_end_timer.setInterval(2000)
        self._meeting_end_timer.timeout.connect(self._poll_meeting_end)

        self.setWindowTitle("TalkTrack - Call Recorder, Transcriber & AI Summarizer")
        self.setMinimumSize(1000, 700)
        self.resize(1260, 800)

        self._setup_menu()
        self._setup_ui()
        self._setup_statusbar()
        self._connect_signals()

        self._really_quit = False
        self._success_pending = False
        self._error_pending = False
        self._current_capture_failures = {}

        self.tray = TrayIcon(self)
        if self.tray.is_supported():
            self.tray.show()
            self.tray.show_requested.connect(self._restore_from_tray)
            self.tray.record_requested.connect(self._start_recording)
            self.tray.pause_requested.connect(self._toggle_pause)
            self.tray.resume_requested.connect(self._toggle_pause)
            self.tray.stop_requested.connect(self._stop_recording)
            self.tray.quit_requested.connect(self._quit_from_tray)
        else:
            import logging
            logging.getLogger("talktrack").warning(
                "System tray not available; minimize-to-tray is disabled."
            )

        QTimer.singleShot(500, self._check_startup_status)

    def _setup_menu(self):
        menubar = self.menuBar()

        # File menu
        file_menu = menubar.addMenu("&File")

        settings_action = QAction("&Settings...", self)
        settings_action.triggered.connect(self._open_settings)
        file_menu.addAction(settings_action)

        file_menu.addSeparator()

        import_action = QAction("&Import Audio...", self)
        import_action.triggered.connect(self._import_audio)
        file_menu.addAction(import_action)

        open_recordings_action = QAction("&Open Recordings Folder", self)
        open_recordings_action.triggered.connect(self._open_recordings_folder)
        file_menu.addAction(open_recordings_action)

        file_menu.addSeparator()

        exit_action = QAction("E&xit", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        # Help menu
        help_menu = menubar.addMenu("&Help")

        whats_new_action = QAction("What's &New...", self)
        whats_new_action.triggered.connect(self._show_whats_new)
        help_menu.addAction(whats_new_action)

        status_action = QAction("&System Status...", self)
        status_action.triggered.connect(self._show_system_status)
        help_menu.addAction(status_action)

        diarization_setup_action = QAction("&Diarization Setup...", self)
        diarization_setup_action.triggered.connect(self._show_diarization_setup)
        help_menu.addAction(diarization_setup_action)

        shortcut_action = QAction("Add to Start &Menu...", self)
        shortcut_action.triggered.connect(self._install_start_menu_shortcut)
        help_menu.addAction(shortcut_action)

        help_menu.addSeparator()

        log_action = QAction("Open &Log File", self)
        log_action.triggered.connect(self._open_log_file)
        help_menu.addAction(log_action)

        report_action = QAction("&Report a Bug...", self)
        report_action.triggered.connect(self._report_bug)
        help_menu.addAction(report_action)

        help_menu.addSeparator()

        support_action = QAction("Support TalkTrack", self)
        support_action.triggered.connect(lambda: webbrowser.open(BMAC_URL))
        help_menu.addAction(support_action)

        help_menu.addSeparator()

        about_action = QAction("&About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)

        # Main splitter: left (controls) | right (tabs)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left panel: controls at top, sources collapsible, recordings below
        left_panel = QWidget()
        left_panel.setObjectName("leftPanel")
        left_panel.setFixedWidth(400)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(8, 8, 8, 8)

        # Recording controls (buttons row + timer/meters row)
        self.recording_controls = RecordingControls()
        left_layout.addWidget(self.recording_controls)

        self.meters_panel = MetersPanel()
        self.meters_panel.setObjectName("metersPanel")
        self.meters_panel.set_gain(self.config.get("audio", "mic_gain"))
        self.meters_panel.gain_changed.connect(self._on_gain_changed)
        left_layout.addWidget(self.meters_panel)

        # Idle-time level monitors. Off by default every launch — user
        # enables them via the Test Mic button in recording_controls.
        # The system monitor uses WASAPI loopback regardless of capture mode
        # (per-app capture is heavier and not worth spinning up for preview).
        self.mic_monitor = MicMonitor(
            sample_rate=self.config.get("audio", "sample_rate"),
            level_callback=self.meters_panel.update_mic_level,
        )
        # Second monitor for dual-mic mode. Both feed the same meter
        # callback so the UI behaves like recording: whichever mic produced
        # the most recent chunk drives the bar (no true sum — matches
        # DualAudioCapture's shared _mic_level_callback semantics).
        self.mic_monitor_2 = MicMonitor(
            sample_rate=self.config.get("audio", "sample_rate"),
            level_callback=self.meters_panel.update_mic_level,
        )
        self.system_monitor = None  # LoopbackStream, created per-test

        # Waveform display (hidden until recording starts)
        self.waveform = WaveformDisplay(
            seconds=5,
            sample_rate=self.config.get("audio", "sample_rate"),
        )
        left_layout.addWidget(self.waveform)

        # Audio sources (collapsible). Stretch is toggled dynamically below.
        self.source_selector = SourceSelector(config=self.config)
        left_layout.addWidget(self.source_selector)

        # Recordings list wrapped in a CollapsibleSection
        recordings_dir = self.config.get("output", "directory")
        self.recordings_list = RecordingsList(recordings_dir)
        self._recordings_section = CollapsibleSection("Recordings")
        self._recordings_section.content_layout().addWidget(self.recordings_list)
        self._recordings_section.set_expanded(True)
        left_layout.addWidget(self._recordings_section, 1)

        # Trailing spacer absorbs space only when both sections are collapsed —
        # otherwise the expanded section claims its stretch factor uncontested.
        left_layout.addStretch(0)
        self._left_layout = left_layout
        self._left_spacer_index = left_layout.count() - 1

        self.source_selector._section.toggled.connect(self._update_left_panel_stretch)
        self._recordings_section.toggled.connect(self._update_left_panel_stretch)
        self._update_left_panel_stretch()

        splitter.addWidget(left_panel)

        # Right panel: tabs for transcript and notes
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 8, 8, 8)

        # Recording header (above tabs)
        self.recording_header = RecordingHeader()
        right_layout.addWidget(self.recording_header)

        self.tabs = QTabWidget()

        # Transcript tab
        self.transcript_viewer = TranscriptViewer(config=self.config)
        self.tabs.addTab(self.transcript_viewer, "Transcript")

        # Notes tab
        self.notes_panel = NotesPanel()
        self.tabs.addTab(self.notes_panel, "Notes")

        # Summary tab
        self.summary_panel = SummaryPanel()
        self.tabs.addTab(self.summary_panel, "Summary")

        # Action Items tab
        self.action_items_panel = ActionItemsPanel()
        self.tabs.addTab(self.action_items_panel, "Action Items")

        # Chat tab
        self.chat_panel = ChatPanel()
        self.tabs.addTab(self.chat_panel, "Chat")

        right_layout.addWidget(self.tabs)
        splitter.addWidget(right_panel)

        splitter.setSizes([400, 860])
        main_layout.addWidget(splitter)

    def _update_left_panel_stretch(self, *_):
        audio_expanded = self.source_selector._section.is_expanded()
        rec_expanded = self._recordings_section.is_expanded()
        self._left_layout.setStretchFactor(
            self.source_selector, 1 if audio_expanded else 0
        )
        self._left_layout.setStretchFactor(
            self._recordings_section, 1 if rec_expanded else 0
        )
        self._left_layout.setStretch(
            self._left_spacer_index, 0 if (audio_expanded or rec_expanded) else 1
        )

    def _setup_statusbar(self):
        self.statusbar = QStatusBar()
        self.setStatusBar(self.statusbar)
        self.status_label = QLabel("Ready")
        self.statusbar.addWidget(self.status_label)
        self.output_status_label = QLabel('')
        self.statusbar.addPermanentWidget(self.output_status_label)

    def _connect_signals(self):
        self.source_selector.output_changed.connect(self._switch_system_output)
        # Recording controls
        self.recording_controls.record_clicked.connect(self._start_recording)
        self.recording_controls.pause_clicked.connect(self._toggle_pause)
        self.recording_controls.stop_clicked.connect(self._stop_recording)
        self.recording_controls.mute_clicked.connect(self._toggle_mute)
        self.recording_controls.test_mic_toggled.connect(self._on_test_mic_toggled)

        # Recorder signals
        self.recorder.state_changed.connect(self._on_state_changed)
        self.recorder.time_updated.connect(self.recording_controls.update_time)
        self.recorder.time_updated.connect(self._on_recording_tick)
        self.recorder.recording_finished.connect(self._on_recording_finished)
        self.recorder.recording_discarded.connect(self._on_recording_discarded)
        self.recorder.error_occurred.connect(self._on_error)
        self.recorder.mic_level.connect(self.meters_panel.update_mic_level)
        self.recorder.mic_level.connect(self.waveform.append_audio)
        self.recorder.system_level.connect(self.meters_panel.update_system_level)
        self.recorder.system_level.connect(self.waveform.append_system_audio)

        # Transcript
        self.transcript_viewer.transcribe_requested.connect(self._start_transcription)
        self.transcript_viewer.cancel_requested.connect(self._cancel_transcription)

        # Recordings list
        self.recordings_list.recording_selected.connect(self._on_recording_selected)
        self.recordings_list.about_to_delete.connect(self._on_recording_about_to_delete)
        self.recordings_list.recording_deleted.connect(self._on_recording_deleted)
        self.recordings_list.search_result_selected.connect(self._on_search_result_selected)

        # Mic device change: restart monitor on new device if it's running
        self.source_selector.mic_changed.connect(self._on_mic_device_changed)

        # Auto-stop when call ends / auto-start when call begins
        self.source_selector.apps_went_inactive.connect(self._on_apps_went_inactive)
        self.source_selector.apps_became_active.connect(self._on_apps_became_active)
        self.recorder.silence_detected.connect(self._on_silence_detected)
        self.recorder.capture_status.connect(self._on_capture_status)
        self.recorder.pid_lost.connect(self._on_pid_lost)
        self.recorder.capture_lost.connect(self._on_capture_lost)

        # Recording header
        self.recording_header.name_changed.connect(self._on_recording_renamed)

        # Transcript editing
        self.transcript_viewer.transcript_changed.connect(self._save_transcript)
        self.transcript_viewer.speaker_names_changed.connect(self._save_speaker_names)
        self.transcript_viewer.speaker_reassigned.connect(self._on_speaker_reassigned)
        self.transcript_viewer.rows_built.connect(self._end_recording_load)

        # Summary / action items
        self.summary_panel.regenerate_requested.connect(self._regenerate_summary)
        self.action_items_panel.regenerate_requested.connect(self._regenerate_summary)
        self.action_items_panel.items_changed.connect(self._on_action_items_changed)

    def _start_recording(self):
        # Any pending auto-record arm becomes moot once recording starts.
        if self._auto_record_timer.isActive():
            self._auto_record_timer.stop()
        self._silent_capture_warned = False
        self._writer_error_warned = False
        self._device_loss_warned = False
        self._system_down_since = None

        mic = self.source_selector.get_selected_mic()
        mic2 = self.source_selector.get_selected_mic2()
        capture_mode = self.source_selector.get_capture_mode()
        app_pids = self.source_selector.get_selected_app_pids()
        loopback = self.source_selector.get_selected_loopback()

        # Validate: need at least one audio source
        if mic is None and mic2 is None and loopback is None and not app_pids:
            QMessageBox.warning(
                self, "No Audio Source",
                "Please select at least one audio source "
                "(microphone, system audio, or app)."
            )
            return

        # Validate: per-app mode needs at least one app checked
        if capture_mode == "per_app" and not app_pids:
            QMessageBox.warning(
                self, "No Apps Selected",
                "Select at least one app to capture, "
                "or switch to 'Capture all system audio' mode."
            )
            return

        # Save capture settings for next session
        self.source_selector.save_capture_settings()

        # Release the test monitors so the recorder can claim the devices.
        # No signal fired — we've already handled the teardown here.
        if self.mic_monitor.is_active:
            self.mic_monitor.stop()
        if self.mic_monitor_2.is_active:
            self.mic_monitor_2.stop()
        self._stop_system_monitor()
        self.recording_controls.clear_test_mic()

        self.recorder.start_recording(
            mic_device=mic,
            loopback_device=loopback,
            capture_mode=capture_mode,
            app_pids=app_pids,
            mic_device_2=mic2,
        )
        # Apply "start muted" setting
        start_muted = self.config.get("audio", "mic_mute_on_start")
        self._mic_muted = bool(start_muted)
        if self.recorder._capture is not None:
            self.recorder._capture.set_muted(self._mic_muted)
        self.recording_controls.set_muted(self._mic_muted)
        self.waveform.set_mic_muted(self._mic_muted)
        # Apply saved mic gain
        mic_gain = self.config.get("audio", "mic_gain")
        if self.recorder._capture is not None:
            self.recorder._capture.set_gain(mic_gain)
        self.notes_panel.set_recording_start(datetime.now())
        self.chat_panel.clear_chat()
        self._manual_muted = bool(start_muted)
        self._windows_mic_muted = False
        self.status_label.setText("Recording...")
        if self.config.get("audio", "follow_windows_mic_mute"):
            self._mic_mute_timer.start()
        self._start_live_transcription()

    def _start_live_transcription(self):
        """Transcribe the new recording while it records, when enabled (#139)."""
        if not self.config.get("transcription", "live"):
            return
        device = self.config.get("transcription", "device")
        if device not in ("intel_gpu", "cuda"):
            return
        if not self.config.get("general", "auto_transcribe"):
            return   # nothing would take the result after Stop
        capture = getattr(self.recorder, "_capture", None)
        session = getattr(self.recorder, "_current_session", None)
        if self.recorder.state != RecordingState.RECORDING or capture is None or not session:
            return
        # The capture's writers name the track files and exist from the start,
        # so the worker mixes exactly the tracks Stop will mix.
        writers = getattr(capture, "_writers", None) or {}
        mic_paths = [writers[k].path for k in ("mic", "mic2") if k in writers]
        system = writers.get("system")
        if not mic_paths and system is None:
            return
        worker = LiveTranscriptionWorker(
            mic_paths, system.path if system is not None else None,
            model_size=self.config.get("transcription", "model_size"),
            language=self.config.get("transcription", "language"),
            device=device,
        )
        worker.session = session
        self._live_workers[session["directory"]] = worker
        worker.start()

    def _take_live_worker(self, session):
        """The live worker that can finish this session's transcript, or None."""
        if not session:
            return None
        worker = self._live_workers.pop(session.get("directory"), None)
        if worker is None:
            return None
        if not worker.usable or not worker.isRunning():
            if worker.failed:
                logger.info("Live transcription unusable (%s); transcribing after Stop",
                            worker.failed)
            worker.cancel()
            return None
        return worker

    def _toggle_pause(self):
        if self.recorder.state == RecordingState.RECORDING:
            self.recorder.pause_recording()
            self.status_label.setText("Paused")
        elif self.recorder.state == RecordingState.PAUSED:
            self.recorder.resume_recording()
            self.status_label.setText("Recording...")

    def _toggle_mute(self):
        """Toggle manual mic mute state mid-recording."""
        if self.recorder.state not in (RecordingState.RECORDING, RecordingState.PAUSED):
            return
        self._manual_muted = not self._manual_muted
        self._apply_effective_mute()

    def _apply_effective_mute(self):
        """Recompute and apply the effective mute: manual OR (follow AND windows)."""
        from app.utils.mic_mute_state import effective_mute
        follow = self.config.get("audio", "follow_windows_mic_mute")
        muted = effective_mute(self._manual_muted, follow, self._windows_mic_muted)
        if muted == self._mic_muted:
            return
        self._mic_muted = muted
        if self.recorder._capture is not None:
            self.recorder._capture.set_muted(self._mic_muted)
        self.recording_controls.set_muted(self._mic_muted)
        self.waveform.set_mic_muted(self._mic_muted)
        if self._mic_muted:
            reason = "Microphone muted"
            if not self._manual_muted and self._windows_mic_muted:
                reason = "Muted by Windows"
            self.status_label.setText(reason)
        else:
            self.status_label.setText("Recording...")

    def _poll_windows_mic_mute(self):
        """Check if the selected mic is muted in Windows (called by timer)."""
        if self.recorder.state not in (RecordingState.RECORDING, RecordingState.PAUSED):
            return
        from app.utils.mic_mute_state import is_mic_muted
        mic_idx = self.source_selector.get_selected_mic()
        if mic_idx is None:
            return
        try:
            import sounddevice as sd
            info = sd.query_devices(mic_idx)
            mic_name = info["name"]
        except Exception:
            return
        muted = is_mic_muted(mic_name)
        if muted is None:
            return
        if muted != self._windows_mic_muted:
            self._windows_mic_muted = muted
            logger.info("Windows mic mute changed: %s", "muted" if muted else "unmuted")
            self._apply_effective_mute()

    def _on_test_mic_toggled(self, enabled):
        """User clicked Test Mic. Start or stop mic + system level monitors."""
        if enabled:
            if self.recorder.state != RecordingState.IDLE:
                # Safety — the button is disabled during recording, but guard
                # against races rather than double-opening the device.
                self.recording_controls.clear_test_mic()
                return
            gain = self.config.get("audio", "mic_gain")
            self.mic_monitor.set_gain(gain)
            self.mic_monitor.start(self.source_selector.get_selected_mic())
            mic2 = self.source_selector.get_selected_mic2()
            if mic2 is not None:
                self.mic_monitor_2.set_gain(gain)
                self.mic_monitor_2.start(mic2)
            self._start_system_monitor()
        else:
            self.mic_monitor.stop()
            self.mic_monitor_2.stop()
            self._stop_system_monitor()
            self.meters_panel.reset()

    def _start_system_monitor(self):
        """Start a buffer-less system audio stream feeding the system meter.

        In per-app mode, uses ProcessAudioCapture on the selected PIDs.
        In legacy mode (or when no PIDs checked), uses LoopbackStream.
        """
        self._stop_system_monitor()
        mode = self.source_selector.get_capture_mode()

        if mode == "per_app":
            pids = self.source_selector.get_selected_app_pids()
            if not pids:
                return
            monitor = ProcessAudioCapture(
                pids=pids,
                sample_rate=self.config.get("audio", "sample_rate"),
                level_callback=self.meters_panel.update_system_level,
            )
            status = monitor.start()
            if status["active"] == 0:
                logger.warning("Test per-app monitor failed: %s", status["failures"])
                self.status_label.setText(
                    f"Test failed: 0 of {status['total']} selected app PIDs activated"
                )
                return
            if status["failures"]:
                logger.warning(
                    "Test per-app monitor: partial activation %d of %d — failures=%s",
                    status["active"], status["total"], status["failures"],
                )
                self.status_label.setText(
                    f"Testing {status['active']} of {status['total']} app PIDs "
                    "(some failed — see log)"
                )
            self.system_monitor = monitor
            return

        # Legacy WASAPI loopback path.
        device = self.source_selector.get_selected_loopback()
        if device is None:
            return
        try:
            device_name = (default_output_name() if device == -1
                           else sd.query_devices(device).get("name", ""))
            self.system_monitor = LoopbackStream(
                device_name=device_name,
                sample_rate=self.config.get("audio", "sample_rate"),
                level_callback=self.meters_panel.update_system_level,
            )
            self.system_monitor.start()
        except Exception as e:
            logger.warning("Test system monitor failed: %s", e)
            self.system_monitor = None

    def _stop_system_monitor(self):
        if self.system_monitor is None:
            return
        try:
            self.system_monitor.stop()
        except Exception as e:
            logger.debug("System monitor stop error: %s", e)
        self.system_monitor = None

    def _on_mic_device_changed(self, device_index):
        """Mic dropdown changed. If the monitor is running, move it to the new device."""
        if self.mic_monitor.is_active:
            self.mic_monitor.start(device_index)

    def _on_gain_changed(self, gain):
        """Slider moved - apply live gain to capture or test monitor, debounce config write."""
        self._pending_gain = float(gain)
        if self.recorder._capture is not None:
            self.recorder._capture.set_gain(gain)
        if self.mic_monitor.is_active:
            self.mic_monitor.set_gain(gain)
        if self.mic_monitor_2.is_active:
            self.mic_monitor_2.set_gain(gain)
        self._gain_save_timer.start(500)

    def _flush_gain_to_config(self):
        """Write pending gain value to config."""
        if self._pending_gain is None:
            return
        if self._pending_gain != self.config.get("audio", "mic_gain"):
            self.config.set("audio", "mic_gain", self._pending_gain)
            self.config.save()
        self._pending_gain = None

    def _stop_recording(self):
        self.recorder.stop_recording()
        self.status_label.setText("Stopping...")

    def _on_apps_went_inactive(self):
        """Auto-stop recording when all selected apps leave their call."""
        # Also cancel a pending auto-record arm: activity dropped before
        # the sustained-activity threshold elapsed.
        if self._auto_record_timer.isActive():
            self._auto_record_timer.stop()
            logger.info("Auto-record cancelled: apps went inactive before threshold")
            self.status_label.setText("Ready")
        if self.recorder.state in (RecordingState.RECORDING, RecordingState.PAUSED):
            if self.source_selector.is_per_app_mode():
                logger.warning("Auto-stop: selected apps went inactive (per-app mode)")
                self.status_label.setText("Call ended — stopping recording...")
                self.recorder.stop_recording()

    def _on_silence_detected(self, seconds):
        """Auto-stop recording when system audio has been silent too long."""
        if self.recorder.state in (RecordingState.RECORDING, RecordingState.PAUSED):
            logger.warning(
                "Auto-stop: silence on system audio for %.1fs (threshold=%.3f, duration=%ss)",
                seconds,
                0.005,
                self.config.get("general", "silence_duration"),
            )
            self.status_label.setText(
                f"Silence detected ({seconds:.0f}s) — stopping recording..."
            )
            self.recorder.stop_recording()

    def _on_apps_became_active(self):
        """Schedule auto-record after a sustained-activity threshold.

        A bare pycaw active-session edge isn't enough — a Teams message
        chime flips the edge briefly, then the session clears and the
        recorder silence-stops. The threshold delays the start and
        rechecks app activity before firing; short blips miss the cutoff.
        """
        if self.recorder.state != RecordingState.IDLE:
            return
        if not self.config.get("general", "auto_record"):
            return
        if not self.source_selector.is_per_app_mode():
            return

        threshold = max(0, int(self.config.get("general", "auto_record_threshold")))
        if threshold == 0:
            self.status_label.setText("Call detected — auto-recording...")
            self._start_recording()
            return

        self.status_label.setText(
            f"Call detected — confirming {threshold}s of sustained activity..."
        )
        self._auto_record_timer.start(threshold * 1000)
        logger.info("Auto-record armed: waiting %ds for sustained activity", threshold)

    def _on_auto_record_timer_fired(self):
        """Threshold elapsed — start only if apps still active."""
        if self.recorder.state != RecordingState.IDLE:
            return
        if not self.config.get("general", "auto_record"):
            return
        if not self.source_selector.is_per_app_mode():
            return
        if not self.source_selector.has_active_checked_apps():
            logger.info("Auto-record cancelled: activity did not persist past threshold")
            self.status_label.setText("Ready")
            return
        logger.info("Auto-record firing after sustained-activity threshold")
        self.status_label.setText("Call detected — auto-recording...")
        self._start_recording()

    def _on_recording_discarded(self, duration):
        """Handle recording discarded due to min length."""
        min_len = self.config.get("general", "min_recording_length")
        self.status_label.setText(
            f"Recording discarded ({duration:.0f}s < {min_len}s minimum)"
        )
        session = getattr(self.recorder, "_current_session", None) or {}
        worker = self._live_workers.pop(session.get("directory"), None)
        if worker is not None:
            worker.cancel()

    def _switch_system_output(self, name):
        capture = self.recorder._capture
        stream = getattr(capture, 'system_stream', None)
        if self.recorder.state in (RecordingState.RECORDING, RecordingState.PAUSED) and hasattr(stream, 'set_device'):
            stream.set_device(name)

    def _on_state_changed(self, state):
        if state == RecordingState.STOPPING:
            # Stop closes and mixes the track files right after this signal;
            # live workers must be done reading them first (#139).
            for worker in self._live_workers.values():
                worker.stop_reading()
        self.recording_controls.set_state(state)
        self._update_meeting_end_watch(state)
        self.source_selector.set_enabled(state == RecordingState.IDLE)
        stream = getattr(self.recorder._capture, 'system_stream', None)
        if state in (RecordingState.RECORDING, RecordingState.PAUSED) and hasattr(stream, 'set_device'):
            self.source_selector.loopback_combo.setEnabled(True)
        if state == RecordingState.IDLE:
            self.output_status_label.clear()
        if hasattr(self, "tray") and self.tray.is_supported():
            self.tray.set_state(state, int(self.recorder.get_elapsed_time()))

        if state == RecordingState.RECORDING:
            self.source_selector.set_recording_active(True)
            if not self.waveform.isVisible():
                self.waveform.start()
            else:
                self.waveform._paint_timer.start()
        elif state == RecordingState.PAUSED:
            self.waveform._paint_timer.stop()
        elif state == RecordingState.IDLE:
            self.source_selector.set_recording_active(False)
            self.waveform.stop()
            self.recording_controls.reset_timer()
            self.meters_panel.reset()
            self._mic_muted = False
            self._manual_muted = False
            self._windows_mic_muted = False
            self._mic_mute_timer.stop()
            self.waveform.set_mic_muted(False)
            self._current_capture_failures = {}
            self.source_selector.mark_capture_failures({})

    # --- Meeting-end prompt ---

    def _update_meeting_end_watch(self, state):
        """One watcher per recording: from the first RECORDING until it stops."""
        if state in (RecordingState.RECORDING, RecordingState.PAUSED):
            if self._meeting_end_watcher is None and self.config.get("general", "meeting_end_prompt"):
                self._meeting_end_watcher = MeetingEndWatcher()
                self._meeting_end_timer.start()
            return
        self._meeting_end_timer.stop()
        self._meeting_end_watcher = None
        if self._meeting_end_dialog is not None:
            self._meeting_end_dialog.dismiss()
            self._meeting_end_dialog = None

    def _poll_meeting_end(self):
        watcher = self._meeting_end_watcher
        if watcher is None:
            return
        try:
            apps = meeting_apps_using_mic(read_mic_usage())
        except Exception:
            logger.debug("Meeting-end poll failed", exc_info=True)
            return
        ended = watcher.update(apps, time.monotonic())
        if ended:
            self._show_meeting_end_prompt(ended)

    def _show_meeting_end_prompt(self, apps):
        from app.ui.meeting_end_dialog import MeetingEndDialog, format_apps

        logger.info("Meeting end: %s stopped using the microphone; asking to stop", ", ".join(apps))
        if self._meeting_end_dialog is not None:
            self._meeting_end_dialog.dismiss()
        dialog = MeetingEndDialog(apps, parent=self)
        dialog.stop_requested.connect(self._on_meeting_end_stop)
        dialog.keep_requested.connect(self._on_meeting_end_keep)
        self._meeting_end_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if hasattr(self, "tray") and self.tray.is_supported():
            self.tray.show_message(
                "Meeting ended?",
                f"{format_apps(apps)} stopped using the microphone. TalkTrack is still recording.",
            )

    def _on_meeting_end_stop(self):
        self._meeting_end_dialog = None
        if self.recorder.state in (RecordingState.RECORDING, RecordingState.PAUSED):
            logger.info("Meeting end: stopping the recording")
            self._stop_recording()

    def _on_meeting_end_keep(self):
        self._meeting_end_dialog = None
        logger.info("Meeting end: user kept recording")

    def _on_recording_tick(self, seconds):
        stream = getattr(self.recorder._capture, 'system_stream', None)
        if hasattr(stream, 'status'):
            self.output_status_label.setText(stream.status)
        if hasattr(self, "tray") and self.tray.is_supported():
            self.tray.set_state(self.recorder.state, int(seconds))
        self._check_silent_capture(seconds)
        self._check_writer_errors()
        self._check_device_loss()

    def _check_silent_capture(self, seconds):
        """Warn once if per-app capture has produced zero audio.

        Conferencing apps (Teams/Zoom/WebEx) opt their call audio out of
        process-loopback: activation succeeds but only silence arrives, and
        the user finds out after the meeting. 15s in with nothing received,
        tell them now.
        """
        if self._silent_capture_warned or seconds < 15:
            return
        if self.recorder.state != RecordingState.RECORDING:
            return
        capture = getattr(self.recorder, "_capture", None)
        if capture is None or capture.system_audio_received():
            return
        self._silent_capture_warned = True
        msg = (
            "No audio has been received from the selected app(s) yet.\n\n"
            "Conferencing apps (Teams, Zoom, WebEx) block per-app capture "
            "of their call audio. To record a call, stop this recording and "
            "switch the audio source to legacy system audio mode."
        )
        self.status_label.setText(
            "Warning: no audio received from selected app(s) — "
            "see Audio Sources."
        )
        if self._is_hidden_to_tray():
            self._flag_error_notification()
        else:
            QMessageBox.warning(self, "Capturing Silence", msg)

    def _check_writer_errors(self):
        """Surface chunk writer errors (disk full, locked file) once (#107)."""
        if getattr(self, "_writer_error_warned", False):
            return
        capture = getattr(self.recorder, "_capture", None)
        if capture is None:
            return
        errors = capture.writer_errors()
        if not errors:
            return
        self._writer_error_warned = True
        tracks = ", ".join(errors.keys())
        detail = "; ".join(f"{k}: {v}" for k, v in errors.items())
        logger.error("Writer error during recording: %s", detail)
        self.status_label.setText(f"Recording error on {tracks} — audio may be incomplete.")
        if self._is_hidden_to_tray():
            self._flag_error_notification()
        else:
            QMessageBox.warning(
                self, "Recording Error",
                f"A write error occurred on track(s): {tracks}.\n\n"
                f"Details: {detail}\n\n"
                "The recording will continue but some audio may be lost.",
            )

    def _check_device_loss(self):
        """Detect loopback device loss during recording (#108)."""
        if getattr(self, "_device_loss_warned", False):
            return
        if self.recorder.state != RecordingState.RECORDING:
            self._system_down_since = None
            return
        capture = getattr(self.recorder, "_capture", None)
        if capture is None:
            return
        stream = capture.system_stream
        if stream is None:
            return
        # System audio opens on its own thread and reconnects by itself when
        # the output changes (#121), so "not open right now" is normal at the
        # start of a recording and during a switch. It is a loss only once it
        # has stayed down (#168).
        if (not hasattr(stream, "is_active") or stream.is_active
                or getattr(stream, "disabled", False) is True):
            self._system_down_since = None
            return
        now = time.monotonic()
        if self._system_down_since is None:
            self._system_down_since = now
        if now - self._system_down_since >= DEVICE_LOSS_GRACE_SECONDS:
            self._device_loss_warned = True
            logger.warning("System audio stream lost during recording")
            self.status_label.setText(
                "System audio lost — output device may have disconnected."
            )
            if self._is_hidden_to_tray():
                self._flag_error_notification()
            else:
                QMessageBox.warning(
                    self, "Audio Device Lost",
                    "The system audio stream stopped unexpectedly.\n\n"
                    "The output device may have been disconnected. "
                    "Microphone recording continues, but system audio "
                    "may be incomplete.",
                )

    def _is_hidden_to_tray(self):
        return hasattr(self, "tray") and self.tray.is_supported() and self.isHidden()

    def _flag_error_notification(self):
        self._error_pending = True
        from app.ui.tray_icon import resolve_overlay
        self.tray.set_overlay(resolve_overlay(self._success_pending, self._error_pending))

    def _flag_success_notification(self):
        self._success_pending = True
        from app.ui.tray_icon import resolve_overlay
        self.tray.set_overlay(resolve_overlay(self._success_pending, self._error_pending))

    # --- Importing existing audio (#165) ---

    def _import_audio(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import Audio", "", IMPORT_FILE_FILTER
        )
        if paths:
            self._start_import(paths)

    def _start_import(self, paths):
        if self._import_worker is not None and self._import_worker.isRunning():
            self.status_label.setText("An import is already running.")
            return
        self._import_shown = False
        self._import_failures = []
        self._import_worker = ImportWorker(paths, self.config.get("output", "directory"))
        self._import_worker.progress.connect(self.status_label.setText)
        self._import_worker.imported.connect(self._on_audio_imported)
        self._import_worker.failed.connect(self._on_import_failed)
        self._import_worker.finished.connect(self._on_import_done)
        self._import_worker.start()

    def _on_audio_imported(self, metadata):
        """A file became a recording: show the batch's first one, transcribe all."""
        self.recordings_list.refresh()
        # Opening a recording while one is being captured would take the
        # notes and transcript panes away from it.
        if not self._import_shown and self.recorder.state == RecordingState.IDLE:
            self._import_shown = True
            self._on_recording_selected(metadata)
        self._start_transcription(metadata["audio_files"]["combined"], metadata)

    def _on_import_failed(self, source, reason):
        self._import_failures.append((source, reason))

    def _on_import_done(self):
        if not self._import_failures:
            return
        lines = [f"{Path(source).name}: {reason}" for source, reason in self._import_failures]
        self._import_failures = []
        self.status_label.setText("Import failed for some files.")
        if self._is_hidden_to_tray():
            self._flag_error_notification()
        else:
            QMessageBox.warning(self, "Import Audio", "\n\n".join(lines))

    def _on_recording_finished(self, session):
        self._current_session = session
        self._transcript = None
        self.status_label.setText("Recording saved.")

        # Clear previous recording's view
        self.transcript_viewer.clear()
        self.summary_panel.clear()
        self.action_items_panel.clear()

        # Set up transcript viewer for new recording
        audio_files = session.get("audio_files", {})
        combined = audio_files.get("combined")
        system = audio_files.get("system")
        mic = audio_files.get("mic")

        audio_for_transcript = combined or system or mic
        self.transcript_viewer.set_audio_path(audio_for_transcript)

        # Save notes typed during the recording into the new session.
        self.notes_panel.set_session_dir(session["directory"], keep_editor_text=True)
        self.notes_panel.save_notes()

        # Refresh recordings list
        self.recordings_list.refresh()

        # Switch to transcript tab
        self.tabs.setCurrentWidget(self.transcript_viewer)

        # Update recording header
        self.recording_header.set_recording(session)

        # Auto-start transcription if enabled, audio available, long enough
        duration = session.get("duration", 0)
        min_duration = self.config.get("transcription", "min_duration")
        auto_transcribe = self.config.get("general", "auto_transcribe")
        if not auto_transcribe:
            if audio_for_transcript:
                self.status_label.setText(
                    "Recording saved — auto-transcribe disabled. "
                    "Use Transcribe button to transcribe manually."
                )
        elif audio_for_transcript and duration >= min_duration:
            self._start_transcription(audio_for_transcript)
            return
        elif audio_for_transcript:
            self.status_label.setText(
                f"Recording too short ({duration:.0f}s < {min_duration}s) — "
                "skipping auto-transcription. Use Transcribe button to transcribe manually."
            )
        # Not transcribed now, so nothing will take a live transcript (#139).
        live = self._live_workers.pop(session.get("directory"), None)
        if live is not None:
            live.cancel()

    def _transcription_busy(self):
        return (
            (self._transcription_worker is not None and self._transcription_worker.isRunning())
            or (self._diarization_worker is not None and self._diarization_worker.isRunning())
            or (self._simple_diarize_worker is not None and self._simple_diarize_worker.isRunning())
        )

    def _start_transcription(self, audio_path, session=None):
        if self._closing:
            return
        # Bind the session at start time — completion handlers must not read
        # self._current_session, which the user may have switched meanwhile.
        if session is None:
            session = self._current_session
        if self._transcription_busy():
            if not any(p[0] == audio_path for p in self._pending_transcriptions):
                self._pending_transcriptions.append((audio_path, session))
                self.status_label.setText(
                    "Transcription queued — another recording is still processing."
                )
            return

        live = self._take_live_worker(session)
        if live is not None and live.finish(audio_path):
            # Transcribed while recording (#139): only the end is left. The
            # live worker takes the job slot and emits what TranscriptionWorker would.
            self._transcription_worker = live
            live.audio_path = audio_path
            live.progress.connect(self._on_transcription_progress)
            live.finished.connect(self._on_transcription_finished)
            live.error.connect(self._on_transcription_error)
            live.cancelled.connect(self._on_transcription_cancelled)
            live.fallback.connect(self._on_live_transcription_fallback)
            self.transcript_viewer.show_progress("Finishing the live transcript...")
            self.status_label.setText("Transcribing...")
            return

        self._start_transcription_worker(audio_path, session)

    def _start_transcription_worker(self, audio_path, session):
        model_size = self.config.get("transcription", "model_size")
        language = self.config.get("transcription", "language")
        device = self.config.get("transcription", "device")
        batch_size = self.config.get("transcription", "batch_size")

        self._transcription_worker = TranscriptionWorker(
            audio_path=audio_path,
            model_size=model_size,
            language=language,
            device=device,
            batch_size=batch_size,
        )
        self._transcription_worker.session = session
        self._transcription_worker.progress.connect(self._on_transcription_progress)
        self._transcription_worker.finished.connect(self._on_transcription_finished)
        self._transcription_worker.error.connect(self._on_transcription_error)
        self._transcription_worker.cancelled.connect(self._on_transcription_cancelled)
        self._transcription_worker.start()

        self.transcript_viewer.show_progress("Starting transcription...")
        self.status_label.setText("Transcribing...")

    def _on_live_transcription_fallback(self, reason):
        """Live transcription could not finish: transcribe the recording normally.

        The job slot is still this recording's, so the worker starts directly
        rather than through the queue.
        """
        live = self._transcription_worker
        logger.warning("Live transcription failed at the end (%s); transcribing again", reason)
        if live is None or self._closing:
            return
        live.wait(5000)   # it returns right after emitting fallback
        self._start_transcription_worker(live.audio_path, getattr(live, "session", None))

    def _cancel_transcription(self):
        if self._transcription_worker and self._transcription_worker.isRunning():
            self._transcription_worker.cancel()
            self.transcript_viewer.show_progress("Cancelling...")

    def _on_transcription_cancelled(self):
        self.transcript_viewer.hide_progress()
        self.status_label.setText("Transcription cancelled.")
        self._process_pending_transcriptions()

    def _process_pending_transcriptions(self):
        if self._closing or self._transcription_busy():
            return
        if not self._pending_transcriptions:
            return
        audio_path, session = self._pending_transcriptions.pop(0)
        self._start_transcription(audio_path, session)

    def _on_transcription_progress(self, message):
        self.transcript_viewer.show_progress(message)
        self.status_label.setText(message)

    def _on_transcription_finished(self, result):
        session = getattr(self._transcription_worker, "session", None)
        diarization_enabled = self.config.get("diarization", "enabled")
        hf_token = self.config.get("diarization", "hf_token")

        if diarization_enabled and hf_token:
            # Run full diarization with pyannote
            self._start_diarization(result, session)
        elif session:
            # Try simple channel-based diarization (off-thread — it reads
            # both full WAVs, which freezes the UI on long recordings).
            audio_files = session.get("audio_files", {})
            mic_path = audio_files.get("mic")
            sys_path = audio_files.get("system")

            if mic_path and sys_path:
                self._start_simple_diarization(result, session, mic_path, sys_path)
            else:
                self._display_final_transcript(result, session)
        else:
            self._display_final_transcript(result, session)

    def _start_simple_diarization(self, transcript_result, session, mic_path, sys_path):
        self._simple_diarize_worker = SimpleDiarizeWorker(
            mic_path, sys_path, transcript_result
        )
        self._simple_diarize_worker.session = session
        self._simple_diarize_worker.finished.connect(self._on_simple_diarization_finished)
        self._simple_diarize_worker.error.connect(self._on_simple_diarization_error)
        self._simple_diarize_worker.start()
        self.transcript_viewer.show_progress("Labeling speakers...")

    def _on_simple_diarization_finished(self, result):
        session = getattr(self._simple_diarize_worker, "session", None)
        self._display_final_transcript(result, session)

    def _on_simple_diarization_error(self, error_msg):
        # Labeling is best-effort — show the unlabeled transcript.
        worker = self._simple_diarize_worker
        self.status_label.setText(error_msg)
        if worker is not None:
            self._display_final_transcript(
                worker.transcript_result, getattr(worker, "session", None)
            )

    def _start_diarization(self, transcript_result, session):
        if self._diarization_worker and self._diarization_worker.isRunning():
            # Shouldn't happen with the serial queue — display rather than drop.
            self._display_final_transcript(transcript_result, session)
            return

        audio_files = session.get("audio_files", {}) if session else {}
        audio_path = audio_files.get("combined") or audio_files.get("system") or audio_files.get("mic")

        if not audio_path:
            self._display_final_transcript(transcript_result, session)
            return

        hf_token = self.config.get("diarization", "hf_token")
        min_speakers = self.config.get("diarization", "min_speakers")
        max_speakers = self.config.get("diarization", "max_speakers")
        device = self.config.get("transcription", "device")

        self._diarization_worker = DiarizationWorker(
            audio_path=audio_path,
            transcript_result=transcript_result,
            hf_token=hf_token,
            min_speakers=min_speakers,
            max_speakers=max_speakers,
            device=device,
            mic_audio_path=audio_files.get("mic"),
            system_audio_path=audio_files.get("system"),
        )
        self._diarization_worker.session = session
        self._diarization_worker.progress.connect(self._on_transcription_progress)
        self._diarization_worker.finished.connect(self._on_diarization_finished)
        self._diarization_worker.error.connect(self._on_diarization_error)
        self._diarization_worker.start()

        self.transcript_viewer.show_progress("Running speaker diarization...")
        self._show_transcript_preview(transcript_result, session)

    def _show_transcript_preview(self, result, session):
        """Show and save the transcript while its speakers are being identified (#134).

        Diarization takes about as long as the recording itself on a CPU, so the
        text would otherwise wait for it. The preview shares its segment objects
        with the diarization worker, which only ever sets .speaker, so edits made
        meanwhile are in the final transcript. Summaries, chat and the job queue
        still wait for the final result.
        """
        if not self._is_current_session(session):
            self._write_transcript_for_session(result, session)
            return
        self.transcript_viewer.display_transcript(result)
        self.transcript_viewer.speakers_pending = True
        self._save_transcript()

    @staticmethod
    def _carry_over_edits(shown, result):
        """Copy text edits from `shown` onto `result`, the same transcript.

        `shown` is a preview the user reopened while diarization ran: reloaded
        from transcript.json, so not the worker's objects. Matches by timestamp
        so that segment splits (#100) don't prevent carry-over of edits on
        unsplit segments.
        """
        if shown is None or shown is result:
            return
        edits = {}
        for seg in shown.segments:
            if seg.original_text:
                edits[(seg.start, seg.end)] = (seg.text, seg.original_text)
        if not edits:
            return
        for seg in result.segments:
            edit = edits.get((seg.start, seg.end))
            if edit:
                seg.text, seg.original_text = edit

    def _finish_diarized_transcript(self, result, session):
        if self._is_current_session(session):
            self._carry_over_edits(self.transcript_viewer._transcript, result)
        self._display_final_transcript(result, session)

    def _on_diarization_finished(self, result):
        worker = self._diarization_worker
        session = getattr(worker, "session", None)
        recognized = self._apply_voice_profiles(
            session, getattr(worker, "speaker_embeddings", None)
        )
        self._finish_diarized_transcript(result, session)
        if recognized and self._is_current_session(session):
            self.status_label.setText(
                "Transcription complete. Recognized by voice: "
                f"{', '.join(recognized)} (check the Speakers panel)."
            )

    def _apply_voice_profiles(self, session, embeddings):
        """Save the recording's speaker centroids and auto-fill known voices.

        Writes speaker_names.json before the transcript is displayed, so both
        the displayed and the not-displayed paths pick the names up. Returns the
        recognized names. Never raises: voice matching must not cost the user
        a finished transcript.
        """
        if (not embeddings or not session or not session.get("directory")
                or not self.config.get("diarization", "voice_profiles")):
            return []
        directory = Path(session["directory"])
        try:
            names = self._read_speaker_names(directory)
            filled, matches = voice_profiles.apply_to_recording(
                directory, embeddings, names, voice_profiles.VoiceProfileStore()
            )
            if filled != names:
                atomic_write_json(directory / "speaker_names.json", filled,
                                  indent=2, ensure_ascii=False)
            return [name for name, _score in matches.values()]
        except Exception:
            logger.warning("Voice profile matching failed", exc_info=True)
            return []

    @staticmethod
    def _read_speaker_names(directory):
        names_path = Path(directory) / "speaker_names.json"
        if not names_path.exists():
            return {}
        try:
            with open(names_path, "r", encoding="utf-8") as f:
                names = json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
        return names if isinstance(names, dict) else {}

    def _on_diarization_error(self, error_msg):
        # Transcription itself succeeded — render it without speaker labels.
        if self._diarization_worker is not None:
            self._finish_diarized_transcript(
                self._diarization_worker.transcript_result,
                getattr(self._diarization_worker, "session", None),
            )
        else:
            self.transcript_viewer.hide_progress()
        self.status_label.setText("Diarization failed - showing transcript without speakers")
        if self._is_hidden_to_tray():
            self._flag_error_notification()
        else:
            QMessageBox.warning(self, "Diarization Error", error_msg)

    def _is_current_session(self, session):
        if session is None or session is self._current_session:
            return True
        if not self._current_session:
            return False
        return session.get("directory") == self._current_session.get("directory")

    def _write_transcript_for_session(self, result, session):
        """Persist a transcript for a session that is no longer displayed."""
        if not session or not session.get("directory"):
            return
        directory = Path(session["directory"])
        names = {}
        names_path = directory / "speaker_names.json"
        if names_path.exists():
            try:
                with open(names_path, "r", encoding="utf-8") as f:
                    names = json.load(f)
            except (json.JSONDecodeError, OSError):
                pass
        try:
            atomic_write_json(directory / "transcript.json",
                              result.to_dict(speaker_names=names),
                              indent=2, ensure_ascii=False)
            atomic_write_text(directory / "transcript.txt",
                              result.to_text(speaker_names=names))
        except OSError:
            self.status_label.setText("Failed to save transcript.")

    def _display_final_transcript(self, result, session=None):
        if session is None:
            session = self._current_session

        if not self._is_current_session(session):
            # Finished after the user switched recordings: save to the
            # recording's own directory, leave the displayed UI alone.
            self._write_transcript_for_session(result, session)
            name = session.get("name") or Path(session.get("directory", "")).name
            self.status_label.setText(f"Transcription of '{name}' complete.")
            self.recordings_list.refresh()
            if self._is_hidden_to_tray():
                self._flag_success_notification()
            self._process_pending_transcriptions()
            return

        self.transcript_viewer.hide_progress()

        # Load speaker names if available
        speaker_names = {}
        voice_matches = {}
        if self._current_session:
            names_path = Path(self._current_session["directory"]) / "speaker_names.json"
            if names_path.exists():
                try:
                    with open(names_path, "r", encoding="utf-8") as f:
                        speaker_names = json.load(f)
                except (json.JSONDecodeError, OSError):
                    pass
            voice_matches = voice_profiles.load_voice_matches(self._current_session["directory"])

        self.transcript_viewer.display_transcript(
            result, speaker_names=speaker_names, voice_matches=voice_matches
        )
        self.status_label.setText("Transcription complete.")
        if self._is_hidden_to_tray():
            self._flag_success_notification()

        # Update recording header with speaker count
        if self._current_session:
            self.recording_header.set_recording(
                self._current_session,
                speaker_count=self.transcript_viewer.get_speaker_count()
            )

        # Save transcript
        self._save_transcript()

        # Auto-summarize if AI provider configured
        self._transcript = result
        self.summary_panel.set_ready()
        self.action_items_panel.set_ready()
        self._maybe_auto_summarize()

        # Update chat panel context
        self._update_chat_context()

        self._process_pending_transcriptions()

    def _on_transcription_error(self, error_msg):
        self.transcript_viewer.hide_progress()
        self.status_label.setText("Transcription failed.")
        if self._is_hidden_to_tray():
            self._flag_error_notification()
        else:
            QMessageBox.warning(self, "Transcription Error", error_msg)
        self._process_pending_transcriptions()

    def _on_recording_about_to_delete(self, directory):
        """Release any file handles on the session about to be deleted.

        Runs BEFORE rmtree so SegmentPlayer's cached audio data is cleared
        and any active playback is stopped. Without this, a Windows file
        lock on the WAV can leave the session folder partially removed.
        """
        if self._current_session and self._current_session.get("directory") == directory:
            # Clearing the audio path stops the player and clears its cache.
            self.transcript_viewer.set_audio_path(None)

    def _on_recording_deleted(self, directory):
        """Clear UI if the deleted recording was currently loaded."""
        if self._current_session and self._current_session.get("directory") == directory:
            self._current_session = None
            self._transcript = None
            self.transcript_viewer.clear()
            self.recording_header.clear()
            self.summary_panel.clear()
            self.action_items_panel.clear()
            self._end_recording_load()
            self.status_label.setText("Recording deleted.")

    def _on_recording_selected(self, metadata):
        """Load a past recording for viewing/transcription."""
        self._begin_recording_load(metadata)
        self._current_session = metadata

        # Clear previous state before loading
        self.transcript_viewer.clear()
        self.summary_panel.clear()
        self.action_items_panel.clear()
        self._transcript = None

        audio_files = metadata.get("audio_files", {})
        audio_path = audio_files.get("combined") or audio_files.get("system") or audio_files.get("mic")
        self.transcript_viewer.set_audio_path(audio_path)

        # Load speaker names
        speaker_names = {}
        names_path = Path(metadata["directory"]) / "speaker_names.json"
        if names_path.exists():
            try:
                with open(names_path, "r", encoding="utf-8") as f:
                    speaker_names = json.load(f)
            except (json.JSONDecodeError, OSError):
                pass

        # Load existing transcript if available
        transcript_path = Path(metadata["directory"]) / "transcript.json"
        if transcript_path.exists():
            try:
                with open(transcript_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                from app.transcription.transcriber import TranscriptSegment
                result = TranscriptResult(
                    segments=[TranscriptSegment.from_dict(s) for s in data["segments"]],
                    language=data.get("language", ""),
                    duration=data.get("duration", 0),
                )
                self.transcript_viewer.display_transcript(
                    result, speaker_names=speaker_names,
                    voice_matches=voice_profiles.load_voice_matches(metadata["directory"]),
                )
                self._transcript = result
            except Exception as e:
                print(f"[MainWindow] Failed to load transcript: {e}")

        # Reopened while its speakers are still being identified: the transcript
        # above is the preview, so say that names are still coming.
        worker = self._diarization_worker
        if (worker is not None and worker.isRunning()
                and getattr(worker, "session", None) is not None
                and self._is_current_session(worker.session)):
            self.transcript_viewer.show_progress("Running speaker diarization...")
            self.transcript_viewer.speakers_pending = True

        # Update recording header
        self.recording_header.set_recording(
            metadata,
            speaker_count=self.transcript_viewer.get_speaker_count()
        )

        # Persist any edits to the previously loaded recording's notes
        # before the editor is repointed, then load this recording's notes.
        self.notes_panel.save_notes()
        self.notes_panel.set_session_dir(metadata["directory"])

        # Load saved summary and action items
        session_dir = Path(metadata["directory"])
        summary_path = session_dir / "summary.md"
        if summary_path.exists():
            try:
                with open(summary_path, "r", encoding="utf-8") as f:
                    self.summary_panel.set_summary(f.read())
            except OSError:
                pass

        actions_path = session_dir / "action_items.json"
        if actions_path.exists():
            try:
                with open(actions_path, "r", encoding="utf-8") as f:
                    self.action_items_panel.set_items(json.load(f))
            except (json.JSONDecodeError, OSError):
                pass

        # Show generate buttons if transcript loaded but no summary/actions yet
        if hasattr(self, '_transcript') and self._transcript is not None:
            self.summary_panel.set_ready()
            self.action_items_panel.set_ready()

        # Update chat panel context for loaded recording
        self._update_chat_context()

        # Switch to transcript tab
        self.tabs.setCurrentWidget(self.transcript_viewer)

        # A long transcript still has rows to build; rows_built ends the load.
        if not self.transcript_viewer.is_building():
            self._end_recording_load()

    def _begin_recording_load(self, metadata):
        """Say that a recording is opening, so the wait is not a mystery (#164)."""
        name = metadata.get("name") or Path(metadata.get("directory", "")).name
        self._loading_message = f"Loading {name}..."
        self.status_label.setText(self._loading_message)
        self.setCursor(Qt.CursorShape.BusyCursor)

    def _end_recording_load(self):
        if self._loading_message is None:
            return
        # Leave a message that has replaced ours, such as a job's progress.
        if self.status_label.text() == self._loading_message:
            self.status_label.setText("")
        self._loading_message = None
        self.unsetCursor()

    def _on_search_result_selected(self, recording_id, timestamp):
        """Load a recording from a search result."""
        recordings_dir = Path(self.config.get("output", "directory"))
        rec_dir = recordings_dir / recording_id
        meta_path = rec_dir / "metadata.json"
        if meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    metadata = json.load(f)
                self._on_recording_selected(metadata)
            except (json.JSONDecodeError, OSError) as e:
                print(f"[MainWindow] Failed to load search result: {e}")

    def _save_transcript(self):
        """Save current transcript to session directory."""
        if not self._current_session or not self.transcript_viewer._transcript:
            return
        result = self.transcript_viewer._transcript
        names = self.transcript_viewer._speaker_names

        try:
            transcript_path = Path(self._current_session["directory"]) / "transcript.json"
            atomic_write_json(transcript_path,
                              result.to_dict(speaker_names=names),
                              indent=2, ensure_ascii=False)
            txt_path = Path(self._current_session["directory"]) / "transcript.txt"
            atomic_write_text(txt_path, result.to_text(speaker_names=names))
        except OSError as e:
            self.status_label.setText(f"Failed to save transcript: {e}")
            return

        self.recordings_list.refresh()

    def _on_speaker_reassigned(self):
        """A line moved to another speaker (#162); transcript_changed saved it."""
        if self._current_session:
            self.recording_header.set_recording(
                self._current_session,
                speaker_count=self.transcript_viewer.get_speaker_count(),
            )
        self._update_chat_context()

    def _save_speaker_names(self, names):
        """Save speaker names to session directory."""
        if not self._current_session:
            return
        names_path = Path(self._current_session["directory"]) / "speaker_names.json"
        try:
            atomic_write_json(names_path, names, indent=2, ensure_ascii=False)
        except OSError as e:
            self.status_label.setText(f"Failed to save speaker names: {e}")

        # Also re-save transcript with updated names
        self._save_transcript()

        if self.config.get("diarization", "voice_profiles"):
            try:
                voice_profiles.train_from_names(
                    self._current_session["directory"], names,
                    voice_profiles.VoiceProfileStore(),
                )
            except Exception:
                logger.warning("Voice profile update failed", exc_info=True)

    def _on_recording_renamed(self, new_name):
        """Handle recording rename from RecordingHeader."""
        if not self._current_session:
            return
        self._current_session["name"] = new_name

        # Update metadata.json
        meta_path = Path(self._current_session["directory"]) / "metadata.json"
        if meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    metadata = json.load(f)
                metadata["name"] = new_name
                atomic_write_json(meta_path, metadata, indent=2, ensure_ascii=False)
            except (json.JSONDecodeError, OSError) as e:
                print(f"Failed to save recording name: {e}")

        self.recordings_list.refresh()

    def _on_error(self, error_msg):
        self.status_label.setText(f"Error: {error_msg}")
        if self._is_hidden_to_tray():
            self._flag_error_notification()
        else:
            QMessageBox.critical(self, "Error", error_msg)

    def _on_capture_status(self, status):
        """Render initial 'K of N apps capturing' feedback after Record start."""
        total = status.get("total", 0)
        active = status.get("active", 0)
        failures = status.get("failures", {})
        self._current_capture_failures = dict(failures)
        self.source_selector.mark_capture_failures(self._current_capture_failures)
        if total > 0 and active < total and active > 0:
            self.status_label.setText(
                f"Recording — capturing {active} of {total} apps"
            )

    def _on_pid_lost(self, pid, error):
        """One PID died during recording. Update the warning label + status bar."""
        logger.warning("PID lost during recording: pid=%s error=%s", pid, error)
        if not hasattr(self, "_current_capture_failures"):
            self._current_capture_failures = {}
        self._current_capture_failures[pid] = error
        self.source_selector.mark_capture_failures(self._current_capture_failures)
        active = len(self.recorder._capture.system_stream.active_pids) \
            if self.recorder._capture and self.recorder._capture.system_stream else 0
        total = active + len(self._current_capture_failures)
        if active > 0:
            self.status_label.setText(
                f"Recording — capturing {active} of {total} apps"
            )

    def _on_capture_lost(self):
        """All selected apps became unavailable. Stop and save what we have."""
        if self.recorder.state not in (RecordingState.RECORDING, RecordingState.PAUSED):
            return
        logger.warning("Auto-stop: capture_lost (all per-app streams unavailable)")
        self.status_label.setText(
            "Capture ended: all selected apps became unavailable"
        )
        self.recorder.stop_recording()

    def _restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._success_pending = False
        self._error_pending = False
        self.tray.set_overlay(None)

    def _quit_from_tray(self):
        self.close()

    def _open_settings(self, tab=None):
        dialog = SettingsDialog(self.config, self)
        if tab:
            dialog.show_tab(tab)
        if dialog.exec():
            # Update recordings list with potentially new directory
            self.recordings_list.recordings_dir = Path(self.config.get("output", "directory"))
            self.recordings_list.refresh()
            # Refresh devices in case hidden devices changed
            self.source_selector.refresh_devices()
            # Update mic2 visibility in case mic_count changed
            self.source_selector.update_mic_count(self.config.get("audio", "mic_count"))

    def _open_recordings_folder(self):
        import os
        recordings_dir = self.config.get("output", "directory")
        os.makedirs(recordings_dir, exist_ok=True)
        os.startfile(recordings_dir)

    def _show_system_status(self):
        dialog = SystemStatusDialog(self.config, self)
        dialog.exec()

    def _show_diarization_setup(self):
        from app.ui.diarization_setup import DiarizationSetupWizard
        wizard = DiarizationSetupWizard(self.config, self)
        wizard.exec()

    def _check_startup_status(self):
        # Show diarization setup wizard first if no HF token configured
        hf_token = self.config.get("diarization", "hf_token")
        if not hf_token:
            self._show_diarization_setup()

        # Run dependency checks in background to avoid blocking the UI.
        import threading
        config_copy = self.config
        def _check():
            try:
                should_show = SystemStatusDialog.should_show_on_startup(config_copy)
            except Exception:
                should_show = False
            self._startup_status_ready.emit(should_show)
        threading.Thread(target=_check, daemon=True).start()

        # One-time offer to add a Start Menu shortcut (correct taskbar icon).
        QTimer.singleShot(1500, self._maybe_offer_start_menu_shortcut)
        # Last of the startup dialogs: what changed since the last start.
        QTimer.singleShot(2500, self._maybe_show_whats_new)

    def _on_startup_status_ready(self, should_show):
        if should_show:
            QTimer.singleShot(300, self._show_startup_status)
        else:
            self._startup_checks_done = True

    def _show_startup_status(self):
        try:
            self._show_system_status()
        finally:
            self._startup_checks_done = True

    def _maybe_show_whats_new(self):
        """Show the notes added since the last start, once (#169).

        Runs after the other startup dialogs. During a recording or while
        hidden to the tray it does nothing and nothing is marked seen, so
        the notes show on the next start.
        """
        if self._closing:
            return
        if self.recorder.state != RecordingState.IDLE or self._is_hidden_to_tray():
            return
        checks_pending = (not self._startup_checks_done
                          and self._whats_new_waits < WHATS_NEW_MAX_WAITS)
        if checks_pending or QApplication.activeModalWidget() is not None:
            self._whats_new_waits += 1
            QTimer.singleShot(1000, self._maybe_show_whats_new)
            return
        seen = self.config.get("general", "whats_new_seen")
        entries, new_seen = whats_new.startup_plan(
            whats_new.ENTRIES, seen,
            fresh=self.config.fresh_install,
            enabled=bool(self.config.get("general", "whats_new_show")),
        )
        if entries:
            self._run_whats_new_dialog(entries, startup=True)
        elif new_seen != seen:
            self.config.set("general", "whats_new_seen", new_seen)

    def _show_whats_new(self):
        entries = sorted(whats_new.ENTRIES, key=lambda e: e["id"], reverse=True)
        self._run_whats_new_dialog(entries, startup=False)

    def _run_whats_new_dialog(self, entries, startup):
        show = bool(self.config.get("general", "whats_new_show"))
        dialog = WhatsNewDialog(entries, show_after_updates=show,
                                startup=startup, parent=self)
        dialog.exec()
        if startup:
            # Seen however it was closed; it must not come back every start.
            self.config.set("general", "whats_new_seen",
                            whats_new.latest_id(whats_new.ENTRIES))
        if dialog.show_after_updates() != show:
            self.config.set("general", "whats_new_show", dialog.show_after_updates())
        kind, _, target = (dialog.action or "").partition(":")
        if kind == "settings":
            self._open_settings(tab=target)

    def _maybe_offer_start_menu_shortcut(self):
        """Offer to add a Start Menu shortcut once, on startup.

        The shortcut targets the venv interpreter and carries TalkTrack's icon +
        AppUserModelID, so Windows shows the correct taskbar icon. We record the
        choice (yes or no) so the user is asked at most once.
        """
        if self.config.get("general", "start_menu_offer_done"):
            return
        if self._is_hidden_to_tray():
            return  # don't pop a modal the user can't see; ask next visible launch
        try:
            from app.utils.start_menu import needs_shortcut, create_shortcut
            app_dir = Path(__file__).parent.parent

            if not needs_shortcut(app_dir):
                self.config.set("general", "start_menu_offer_done", True)
                return

            reply = QMessageBox.question(
                self,
                "Add TalkTrack to Start Menu",
                "Add a TalkTrack shortcut to your Start Menu?\n\n"
                "This gives the correct taskbar icon. Once it's running you can "
                "right-click the taskbar icon and choose Pin to taskbar.\n\n"
                "You can also do this later from Help > Add to Start Menu.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            # Record the choice either way so we don't ask again.
            self.config.set("general", "start_menu_offer_done", True)

            if reply == QMessageBox.StandardButton.Yes:
                create_shortcut(app_dir)
                QMessageBox.information(
                    self, "Start Menu Shortcut",
                    "Shortcut created. The taskbar icon updates next time you "
                    "launch from the Start Menu."
                )
        except Exception as e:
            import logging
            logging.getLogger("talktrack").warning(
                "Start Menu shortcut offer failed: %s", e
            )

    def _open_log_file(self):
        import os
        from app.utils.bug_report import get_log_file
        log_path = get_log_file()
        if log_path.exists():
            os.startfile(str(log_path))
        else:
            QMessageBox.information(self, "Log File", "No log file found yet.")

    def _report_bug(self):
        from app.utils.bug_report import build_bug_report_url
        webbrowser.open(build_bug_report_url())

    def _install_start_menu_shortcut(self):
        """Create a Start Menu shortcut for proper taskbar icon."""
        try:
            from app.utils.start_menu import needs_shortcut, create_shortcut, shortcut_path
            app_dir = Path(__file__).parent.parent

            if not needs_shortcut(app_dir):
                QMessageBox.information(
                    self, "Start Menu Shortcut",
                    f"Shortcut already exists:\n{shortcut_path()}"
                )
                return

            reply = QMessageBox.question(
                self,
                "Add to Start Menu",
                "This will create a TalkTrack shortcut in your Start Menu.\n\n"
                f"Location:\n{shortcut_path()}\n\n"
                "This also helps Windows show the correct taskbar icon.\n\n"
                "Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

            create_shortcut(app_dir)
            QMessageBox.information(
                self, "Start Menu Shortcut",
                "Shortcut created! TalkTrack is now in the Start Menu.\n\n"
                "The taskbar icon should update next time you launch the app."
            )
        except Exception as e:
            QMessageBox.warning(
                self, "Start Menu Shortcut",
                f"Could not create shortcut:\n{e}"
            )

    def _show_about(self):
        dialog = AboutDialog(self)
        dialog.exec()

    def _update_chat_context(self):
        if self._transcript:
            speaker_names = getattr(self, '_speaker_names', {})
            if not speaker_names:
                speaker_names = self.transcript_viewer._speaker_names
            context = build_chat_context(self._transcript.segments, speaker_names)
            self.chat_panel.set_context(context)

        if self._current_session:
            self.chat_panel.set_session_dir(self._current_session["directory"])

        from app.ai.provider_factory import provider_configured
        self.chat_panel.set_provider_source(
            self._chat_provider,
            provider_configured(self.config.data.get("ai", {})),
        )

    def _chat_provider(self):
        """The chat provider, created on first use and kept until AI settings change.

        Called from ChatWorker's thread: creating a provider loads its SDK,
        which froze the window for seconds when opening a recording (#164).
        """
        from app.ai.provider_factory import create_provider
        ai_config = self.config.data.get("ai", {})
        key = json.dumps(ai_config, sort_keys=True, default=str)
        if self._chat_provider_cache is None or self._chat_provider_cache[0] != key:
            self._chat_provider_cache = (key, create_provider(ai_config))
        return self._chat_provider_cache[1]

    def _maybe_auto_summarize(self):
        if not self.config.get("general", "auto_transcribe"):
            return
        if not self.config.get("ai", "auto_summarize"):
            return
        if self.config.get("ai", "provider") == "none":
            return
        if not getattr(self, '_transcript', None):
            return
        self._run_summarize()

    def _regenerate_summary(self):
        if not getattr(self, '_transcript', None):
            return
        self._run_summarize()

    def _run_summarize(self):
        from app.ai.provider_factory import provider_configured

        if self._summarize_worker is not None and self._summarize_worker.isRunning():
            return
        if not provider_configured(self.config.data.get("ai", {})):
            return

        self.summary_panel.set_loading()
        self.action_items_panel.set_loading()

        self._summarize_worker = SummarizeWorker(
            self._chat_provider,
            self._transcript.segments,
            self.transcript_viewer._speaker_names,
            self.notes_panel.get_text(),
            self.summary_panel.get_instruction(),
        )
        # Results go to this recording, even if another is shown when they
        # arrive (#88), as with the transcription workers.
        self._summarize_worker.session = self._current_session
        self._summarize_worker.summary_ready.connect(self._on_summary_ready)
        self._summarize_worker.actions_ready.connect(self._on_actions_ready)
        self._summarize_worker.error.connect(self._on_summarize_error)
        self._summarize_worker.start()

    def _on_summarize_error(self, error_msg):
        self.status_label.setText(f"AI error: {error_msg}")
        if not self._is_current_session(getattr(self._summarize_worker, "session", None)):
            return  # the panels now show another recording
        self.summary_panel.set_error()
        self.action_items_panel.set_error()

    def _on_summary_ready(self, summary):
        session = getattr(self._summarize_worker, "session", None)
        if self._is_current_session(session):
            self.summary_panel.set_summary(summary)
        if session:
            path = Path(session["directory"]) / "summary.md"
            try:
                atomic_write_text(path, summary)
            except OSError:
                self.status_label.setText("Failed to save summary.")

    def _on_actions_ready(self, items):
        session = getattr(self._summarize_worker, "session", None)
        if self._is_current_session(session):
            self.action_items_panel.set_items(items)
        self._save_action_items(items, session)

    def _on_action_items_changed(self, items):
        """The user edited the shown recording's action items."""
        self._save_action_items(items, self._current_session)

    def _save_action_items(self, items, session):
        if session:
            path = Path(session["directory"]) / "action_items.json"
            try:
                atomic_write_json(path, items, indent=2)
            except OSError:
                self.status_label.setText("Failed to save action items.")

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange:
            if self.windowState() & Qt.WindowState.WindowMinimized:
                if self.config.get("general", "minimize_to_tray") and self.tray.is_supported():
                    self.setWindowState(Qt.WindowState.WindowNoState)
                    self.hide()
                    if self.config.get("general", "show_tray_hint"):
                        self.tray.show_hint_balloon()
                        self.config.set("general", "show_tray_hint", False)
                    event.accept()
                    return
        super().changeEvent(event)

    def closeEvent(self, event):
        if not self._really_quit:
            if not self._confirm_exit():
                event.ignore()
                return
            self._really_quit = True

        # Blocks _start_transcription, so stopping the recorder below can't
        # auto-spawn a new worker while the event loop is exiting.
        self._closing = True
        self._pending_transcriptions.clear()

        if self._gain_save_timer.isActive():
            self._gain_save_timer.stop()
            self._flush_gain_to_config()
        if self._auto_record_timer.isActive():
            self._auto_record_timer.stop()
        if hasattr(self, "mic_monitor"):
            self.mic_monitor.stop()
        if hasattr(self, "mic_monitor_2"):
            self.mic_monitor_2.stop()
        if hasattr(self, "system_monitor"):
            self._stop_system_monitor()
        if self.recorder.state != RecordingState.IDLE:
            self.recorder.stop_recording()
        self._shutdown_workers()
        self.config.save()
        if hasattr(self, "tray"):
            self.tray.hide()
        event.accept()

    def _shutdown_workers(self):
        """Stop background QThreads before the event loop exits.

        A QThread destroyed while running aborts the process. Transcription
        cancels cooperatively; diarization/summarize/chat block in native or
        network code, so after a bounded wait terminate() is the last resort —
        risky in general, but the process is exiting anyway.
        """
        if self._transcription_worker is not None and self._transcription_worker.isRunning():
            self._transcription_worker.cancel()
        # Live workers still waiting for their job (#139) are cancelled too.
        live_workers = list(self._live_workers.values())
        self._live_workers.clear()
        for live in live_workers:
            live.cancel()
        if self._import_worker is not None:
            self._import_worker.cancel()
        workers = [
            self._import_worker,
            self._transcription_worker,
            self._diarization_worker,
            self._simple_diarize_worker,
            self._summarize_worker,
            self.chat_panel.active_worker(),
            self.recordings_list.active_search_worker(),
            *live_workers,
        ]
        for worker in workers:
            if worker is None or not worker.isRunning():
                continue
            if not worker.wait(5000):
                worker.terminate()
                worker.wait(1000)

    def _confirm_exit(self):
        """Show the exit-confirmation dialog. Returns True if user wants to quit."""
        if self.recorder.state != RecordingState.IDLE:
            body = (
                "A recording is in progress. Exiting will stop and save "
                "the current recording. Continue?"
            )
        else:
            body = "Are you sure you want to exit?"
        reply = QMessageBox.question(
            self,
            "Exit TalkTrack?",
            body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        return reply == QMessageBox.StandardButton.Yes
