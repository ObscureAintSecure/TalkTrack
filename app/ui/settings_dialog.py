from PyQt6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget,
    QLabel, QComboBox, QSpinBox, QCheckBox, QLineEdit, QListWidget,
    QPushButton, QFileDialog, QGroupBox, QFormLayout, QMessageBox
)
from PyQt6.QtCore import Qt, pyqtSignal

from app.utils import credentials


class SettingsDialog(QDialog):
    """Settings dialog for configuring recording and transcription options."""

    _gpu_result = pyqtSignal(str, dict)  # ("cuda"|"intel_gpu", info dict)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self._gpu_result.connect(self._on_gpu_result)
        self.setWindowTitle("Settings")
        self.setMinimumSize(500, 450)
        self._setup_ui()
        self._load_settings()

    def show_tab(self, title):
        """Bring a tab to the front by its title, ignoring case."""
        for i in range(self._tabs.count()):
            if self._tabs.tabText(i).lower() == str(title).lower():
                self._tabs.setCurrentIndex(i)
                return

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        tabs = self._tabs = QTabWidget()

        # General Tab
        general_tab = QWidget()
        general_layout = QVBoxLayout(general_tab)

        recording_group = QGroupBox("Recording")
        recording_form = QFormLayout(recording_group)

        self.min_recording_spin = QSpinBox()
        self.min_recording_spin.setRange(0, 300)
        self.min_recording_spin.setSuffix(" seconds")
        self.min_recording_spin.setSpecialValueText("Keep all recordings")
        self.min_recording_spin.setToolTip(
            "Automatically discard recordings shorter than this duration.\n"
            "Set to 0 to keep all recordings regardless of length."
        )
        recording_form.addRow("Min recording length:", self.min_recording_spin)

        self.auto_record_cb = QCheckBox("Auto-record when selected app starts a call")
        self.auto_record_cb.setToolTip(
            "Automatically start recording when a checked app in the\n"
            "per-app picker becomes active (joins a call).\n"
            "Requires per-app capture mode on Windows 11."
        )
        recording_form.addRow(self.auto_record_cb)

        self.auto_record_threshold_spin = QSpinBox()
        self.auto_record_threshold_spin.setRange(0, 60)
        self.auto_record_threshold_spin.setSuffix(" seconds")
        self.auto_record_threshold_spin.setSpecialValueText("Start immediately")
        self.auto_record_threshold_spin.setToolTip(
            "Require sustained app activity for this many seconds before\n"
            "auto-recording actually starts. Prevents brief sounds (like\n"
            "a Teams message chime) from kicking off a recording that\n"
            "then silence-stops. Set to 0 to disable the threshold."
        )
        recording_form.addRow("Auto-record threshold:", self.auto_record_threshold_spin)

        self.auto_transcribe_cb = QCheckBox("Automatically transcribe after recording")
        self.auto_transcribe_cb.setToolTip(
            "When checked, TalkTrack runs Whisper on the recording as soon\n"
            "as it stops. When unchecked, transcripts must be kicked off\n"
            "manually from the Transcript tab. Auto-summary is skipped too."
        )
        recording_form.addRow(self.auto_transcribe_cb)

        self.silence_auto_stop_cb = QCheckBox("Auto-stop recording after sustained silence")
        self.silence_auto_stop_cb.setToolTip(
            "Automatically stop recording when the system/app audio\n"
            "has been silent for the configured duration.\n"
            "Only monitors remote audio, not your microphone."
        )
        recording_form.addRow(self.silence_auto_stop_cb)

        self.silence_duration_spin = QSpinBox()
        self.silence_duration_spin.setRange(5, 300)
        self.silence_duration_spin.setSuffix(" seconds")
        self.silence_duration_spin.setToolTip(
            "How many seconds of silence on the remote audio\n"
            "before auto-stopping the recording."
        )
        recording_form.addRow("Silence duration:", self.silence_duration_spin)

        self.meeting_end_prompt_cb = QCheckBox("Ask to stop when the meeting app leaves the call")
        self.meeting_end_prompt_cb.setToolTip(
            "While recording, watch which meeting apps (Teams, Zoom, Webex,\n"
            "Slack, browsers) are using the microphone. When they all let go\n"
            "of it, ask whether to stop; with no answer the recording stops\n"
            "after 60 seconds."
        )
        recording_form.addRow(self.meeting_end_prompt_cb)

        self.mic_mute_on_start_cb = QCheckBox("Start recordings with microphone muted")
        self.mic_mute_on_start_cb.setToolTip(
            "When checked, new recordings begin with the mic muted.\n"
            "Toggle mute anytime during recording via the Mute button.\n"
            "Applies to both mics when dual-mic mode is configured."
        )
        recording_form.addRow(self.mic_mute_on_start_cb)

        self.follow_windows_mute_cb = QCheckBox("Follow Windows microphone mute")
        self.follow_windows_mute_cb.setToolTip(
            "When checked, TalkTrack mutes its mic track whenever\n"
            "the selected microphone is muted in Windows (Sound\n"
            "settings, keyboard mute key, or headset mute button).\n"
            "A manual mute in TalkTrack is never overridden."
        )
        recording_form.addRow(self.follow_windows_mute_cb)

        self.minimize_to_tray_cb = QCheckBox("When minimized, hide to system tray")
        self.minimize_to_tray_cb.setToolTip(
            "Keeps TalkTrack out of the taskbar when minimized.\n"
            "Right-click the tray icon to restore or stop recording."
        )
        recording_form.addRow(self.minimize_to_tray_cb)

        self.whats_new_cb = QCheckBox("Show what's new after an update")
        self.whats_new_cb.setToolTip(
            "Help > What's New shows the list at any time."
        )
        recording_form.addRow(self.whats_new_cb)

        general_layout.addWidget(recording_group)

        secrets_group = QGroupBox("API keys and tokens")
        secrets_form = QFormLayout(secrets_group)
        self.secret_store_combo = QComboBox()
        self.secret_store_combo.addItem(
            "Windows Credential Manager", credentials.CREDENTIAL_MANAGER)
        self.secret_store_combo.addItem(
            "Settings file (encrypted)", credentials.SETTINGS_FILE)
        self.secret_store_combo.setToolTip(
            "Where AI provider API keys and the HuggingFace token are kept.\n"
            "Credential Manager: outside settings.json, under TalkTrack/...\n"
            "Settings file: inside settings.json, encrypted for your Windows\n"
            "account on this PC. Saving moves existing keys to the choice.\n"
            "Either way, keys must be entered again on another PC."
        )
        secrets_form.addRow("Store in:", self.secret_store_combo)
        general_layout.addWidget(secrets_group)
        general_layout.addStretch()

        tabs.addTab(general_tab, "General")

        # Audio Tab
        audio_tab = QWidget()
        audio_layout = QVBoxLayout(audio_tab)

        audio_group = QGroupBox("Audio Settings")
        audio_form = QFormLayout(audio_group)

        self.sample_rate_combo = QComboBox()
        self.sample_rate_combo.addItem("16000 Hz (recommended for speech)", 16000)
        self.sample_rate_combo.addItem("22050 Hz", 22050)
        self.sample_rate_combo.addItem("44100 Hz (CD quality)", 44100)
        self.sample_rate_combo.addItem("48000 Hz", 48000)
        audio_form.addRow("Sample Rate:", self.sample_rate_combo)

        self.channels_combo = QComboBox()
        self.channels_combo.addItem("Mono (recommended)", 1)
        self.channels_combo.addItem("Stereo", 2)
        audio_form.addRow("Channels:", self.channels_combo)

        self.mic_count_combo = QComboBox()
        self.mic_count_combo.addItem("1 microphone", 1)
        self.mic_count_combo.addItem("2 microphones", 2)
        self.mic_count_combo.setToolTip(
            "Use 2 microphones to capture from both your main mic\n"
            "and headset mic simultaneously. Both are mixed into\n"
            "a single microphone track."
        )
        audio_form.addRow("Microphone inputs:", self.mic_count_combo)

        audio_layout.addWidget(audio_group)

        # Hidden devices group
        hidden_group = QGroupBox("Hidden Devices")
        hidden_layout = QVBoxLayout(hidden_group)

        hidden_help = QLabel(
            "Hide audio devices whose name contains any of these keywords.\n"
            "Matching devices won't appear in the mic or system audio dropdowns."
        )
        hidden_help.setWordWrap(True)
        hidden_help.setStyleSheet("color: #a6adc8; font-size: 12px;")
        hidden_layout.addWidget(hidden_help)

        self.hidden_devices_list = QListWidget()
        self.hidden_devices_list.setMaximumHeight(100)
        hidden_layout.addWidget(self.hidden_devices_list)

        hidden_btn_row = QHBoxLayout()
        self.hidden_device_input = QLineEdit()
        self.hidden_device_input.setPlaceholderText("e.g. Voicemeeter, Virtual Cable")
        self.hidden_device_input.returnPressed.connect(self._add_hidden_device)
        hidden_btn_row.addWidget(self.hidden_device_input)

        add_btn = QPushButton("Add")
        add_btn.setFixedWidth(60)
        add_btn.clicked.connect(self._add_hidden_device)
        hidden_btn_row.addWidget(add_btn)

        remove_btn = QPushButton("Remove")
        remove_btn.setFixedWidth(70)
        remove_btn.clicked.connect(self._remove_hidden_device)
        hidden_btn_row.addWidget(remove_btn)

        hidden_layout.addLayout(hidden_btn_row)
        audio_layout.addWidget(hidden_group)

        audio_layout.addStretch()

        tabs.addTab(audio_tab, "Audio")

        # Output Tab
        output_tab = QWidget()
        output_layout = QVBoxLayout(output_tab)

        output_group = QGroupBox("Output Settings")
        output_form = QFormLayout(output_group)

        dir_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit()
        dir_row.addWidget(self.output_dir_edit)
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self._browse_output_dir)
        dir_row.addWidget(self.browse_btn)
        output_form.addRow("Output Directory:", dir_row)

        self.format_combo = QComboBox()
        self.format_combo.addItem("WAV (lossless)", "wav")
        self.format_combo.addItem("MP3 (compressed, requires FFmpeg)", "mp3")
        output_form.addRow("Output Format:", self.format_combo)

        output_layout.addWidget(output_group)
        output_layout.addStretch()

        tabs.addTab(output_tab, "Output")

        # Transcription Tab
        transcription_tab = QWidget()
        transcription_layout = QVBoxLayout(transcription_tab)

        whisper_group = QGroupBox("Whisper Transcription")
        whisper_form = QFormLayout(whisper_group)

        self.model_combo = QComboBox()
        self.model_combo.addItem("tiny (fastest, least accurate)", "tiny")
        self.model_combo.addItem("base (fast, good accuracy)", "base")
        self.model_combo.addItem("small (balanced)", "small")
        self.model_combo.addItem("medium (slower, better accuracy)", "medium")
        self.model_combo.addItem("large-v3 (slowest, best accuracy)", "large-v3")
        self.model_combo.addItem("large-v3-turbo (near large-v3 accuracy, much faster)", "large-v3-turbo")
        whisper_form.addRow("Model Size:", self.model_combo)

        self.device_combo = QComboBox()
        self.device_combo.addItem("CPU", "cpu")
        self.device_combo.addItem("CUDA (NVIDIA GPU)", "cuda")
        self.device_combo.addItem("Intel GPU (OpenVINO)", "intel_gpu")
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        whisper_form.addRow("Compute Device:", self.device_combo)

        self.gpu_status_label = QLabel("")
        self.gpu_status_label.setWordWrap(True)
        self.gpu_status_label.setOpenExternalLinks(True)
        self.gpu_status_label.setVisible(False)
        whisper_form.addRow("", self.gpu_status_label)

        self.language_edit = QLineEdit()
        self.language_edit.setPlaceholderText("auto-detect (leave empty)")
        whisper_form.addRow("Language:", self.language_edit)

        self.min_duration_spin = QSpinBox()
        self.min_duration_spin.setRange(0, 300)
        self.min_duration_spin.setSuffix(" seconds")
        self.min_duration_spin.setSpecialValueText("Always transcribe")
        self.min_duration_spin.setToolTip(
            "Skip auto-transcription for recordings shorter than this duration.\n"
            "Set to 0 to always auto-transcribe."
        )
        whisper_form.addRow("Min duration to auto-transcribe:", self.min_duration_spin)

        self.batch_size_spin = QSpinBox()
        self.batch_size_spin.setRange(1, 16)
        self.batch_size_spin.setSpecialValueText("1 (sequential / classic)")
        self.batch_size_spin.setToolTip(
            "1 (the default) is the classic sequential path and keeps cross-chunk\n"
            "context. Higher values decode VAD-chunked audio in parallel, which is\n"
            "faster on long recordings and especially on CUDA, but drops that\n"
            "context and uses more RAM."
        )
        whisper_form.addRow("Batch size:", self.batch_size_spin)

        self.live_cb = QCheckBox("Transcribe while recording")
        self.live_cb.setToolTip(
            "Transcribes each recording as it is recorded, so the transcript is\n"
            "ready seconds after Stop instead of minutes.\n"
            "Requires a GPU compute device (CUDA or Intel GPU)."
        )
        whisper_form.addRow("", self.live_cb)

        transcription_layout.addWidget(whisper_group)

        # Diarization group
        diarization_group = QGroupBox("Speaker Diarization")
        diarization_form = QFormLayout(diarization_group)

        self.diarization_enabled = QCheckBox("Enable speaker diarization")
        diarization_form.addRow(self.diarization_enabled)

        self.hf_token_edit = QLineEdit()
        self.hf_token_edit.setPlaceholderText("hf_xxxxxxxxxxxx")
        self.hf_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        diarization_form.addRow("HuggingFace Token:", self.hf_token_edit)

        token_help = QLabel(
            '<a href="https://huggingface.co/settings/tokens" '
            'style="color: #89b4fa;">Get token</a> | '
            '<a href="https://huggingface.co/pyannote/speaker-diarization-community-1" '
            'style="color: #89b4fa;">Accept model terms</a>'
        )
        token_help.setOpenExternalLinks(True)
        diarization_form.addRow("", token_help)

        self.setup_wizard_btn = QPushButton("Setup Wizard...")
        self.setup_wizard_btn.setToolTip("Open the step-by-step diarization setup guide")
        self.setup_wizard_btn.clicked.connect(self._open_setup_wizard)
        diarization_form.addRow("", self.setup_wizard_btn)

        self.min_speakers_spin = QSpinBox()
        self.min_speakers_spin.setRange(0, 20)
        self.min_speakers_spin.setSpecialValueText("Auto")
        diarization_form.addRow("Min Speakers:", self.min_speakers_spin)

        self.max_speakers_spin = QSpinBox()
        self.max_speakers_spin.setRange(0, 20)
        self.max_speakers_spin.setSpecialValueText("Auto")
        diarization_form.addRow("Max Speakers:", self.max_speakers_spin)

        self.voice_profiles_cb = QCheckBox("Recognize returning speakers by voice")
        self.voice_profiles_cb.setToolTip(
            "When you name a speaker, TalkTrack saves a voice profile for that name "
            "and fills it in automatically on later recordings.\n"
            "Voice profiles are biometric data. They are stored only on this computer "
            "(~/.talktrack/voice_profiles.json)."
        )
        diarization_form.addRow(self.voice_profiles_cb)

        self.manage_voice_profiles_btn = QPushButton("Manage Voice Profiles...")
        self.manage_voice_profiles_btn.clicked.connect(self._open_voice_profiles)
        diarization_form.addRow("", self.manage_voice_profiles_btn)

        transcription_layout.addWidget(diarization_group)
        transcription_layout.addStretch()

        tabs.addTab(transcription_tab, "Transcription")

        # AI Assistant Tab
        ai_tab = QWidget()
        ai_layout = QVBoxLayout(ai_tab)

        ai_group = QGroupBox("AI Provider")
        ai_form = QFormLayout(ai_group)

        self.ai_provider_combo = QComboBox()
        self.ai_provider_combo.addItem("None (disabled)", "none")
        self.ai_provider_combo.addItem("Claude (Anthropic)", "claude")
        self.ai_provider_combo.addItem("OpenAI", "openai")
        self.ai_provider_combo.addItem("Grok (xAI)", "grok")
        self.ai_provider_combo.addItem("Gemini (Google)", "gemini")
        self.ai_provider_combo.addItem("Mistral", "mistral")
        self.ai_provider_combo.addItem("Groq (GroqCloud)", "groq")
        self.ai_provider_combo.addItem("Local Model", "local")
        self.ai_provider_combo.currentIndexChanged.connect(self._on_ai_provider_changed)
        ai_form.addRow("Provider:", self.ai_provider_combo)

        self.ai_package_label = QLabel("")
        self.ai_package_label.setWordWrap(True)
        self.ai_package_label.setVisible(False)
        ai_form.addRow("", self.ai_package_label)

        self.ai_api_key_label = QLabel("API Key:")
        self.ai_api_key = QLineEdit()
        self.ai_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key.setPlaceholderText("Enter API key...")
        self.ai_api_key.textChanged.connect(self._update_api_key_status)
        ai_form.addRow(self.ai_api_key_label, self.ai_api_key)

        self.ai_key_status = QLabel("")
        self.ai_key_status.setVisible(False)
        ai_form.addRow("", self.ai_key_status)

        self.ai_model = QComboBox()
        self.ai_model.setEditable(True)
        ai_form.addRow("Model:", self.ai_model)

        self.ai_local_label = QLabel("Local Model:")
        self.ai_local_path = QLineEdit()
        self.ai_local_path.setPlaceholderText("Path to GGUF model file...")
        self.ai_local_browse = QPushButton("Browse...")
        self.ai_local_browse.clicked.connect(self._browse_local_model)
        local_row = QHBoxLayout()
        local_row.addWidget(self.ai_local_path)
        local_row.addWidget(self.ai_local_browse)
        ai_form.addRow(self.ai_local_label, local_row)

        self.ai_test_btn = QPushButton("Test Connection")
        self.ai_test_btn.clicked.connect(self._test_ai_connection)
        ai_form.addRow("", self.ai_test_btn)

        ai_layout.addWidget(ai_group)

        # Auto features group
        features_group = QGroupBox("Automatic Features")
        features_form = QFormLayout(features_group)
        self.auto_summarize_cb = QCheckBox("Generate summary after transcription")
        features_form.addRow(self.auto_summarize_cb)
        ai_layout.addWidget(features_group)

        ai_layout.addStretch()
        tabs.addTab(ai_tab, "AI Assistant")

        layout.addWidget(tabs)

        # OK / Cancel buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        ok_btn = QPushButton("Save")
        ok_btn.clicked.connect(self._save_and_close)
        btn_row.addWidget(ok_btn)

        layout.addLayout(btn_row)

    def _load_settings(self):
        # General
        min_rec = self.config.get("general", "min_recording_length")
        self.min_recording_spin.setValue(min_rec if min_rec else 0)
        self.auto_record_cb.setChecked(self.config.get("general", "auto_record"))
        self.auto_record_threshold_spin.setValue(
            self.config.get("general", "auto_record_threshold")
        )
        self.auto_transcribe_cb.setChecked(self.config.get("general", "auto_transcribe"))
        self.silence_auto_stop_cb.setChecked(self.config.get("general", "silence_auto_stop"))
        self.silence_duration_spin.setValue(self.config.get("general", "silence_duration"))
        self.meeting_end_prompt_cb.setChecked(self.config.get("general", "meeting_end_prompt"))
        self.mic_mute_on_start_cb.setChecked(self.config.get("audio", "mic_mute_on_start"))
        self.follow_windows_mute_cb.setChecked(self.config.get("audio", "follow_windows_mic_mute"))
        self.minimize_to_tray_cb.setChecked(self.config.get("general", "minimize_to_tray"))
        self.whats_new_cb.setChecked(bool(self.config.get("general", "whats_new_show")))

        # Audio
        sr = self.config.get("audio", "sample_rate")
        idx = self.sample_rate_combo.findData(sr)
        if idx >= 0:
            self.sample_rate_combo.setCurrentIndex(idx)

        ch = self.config.get("audio", "channels")
        idx = self.channels_combo.findData(ch)
        if idx >= 0:
            self.channels_combo.setCurrentIndex(idx)

        mic_count = self.config.get("audio", "mic_count")
        idx = self.mic_count_combo.findData(mic_count)
        if idx >= 0:
            self.mic_count_combo.setCurrentIndex(idx)

        idx = self.secret_store_combo.findData(
            credentials.normalize_store(self.config.get("general", "secret_store")))
        if idx >= 0:
            self.secret_store_combo.setCurrentIndex(idx)

        # Hidden devices
        hidden = self.config.get("audio", "hidden_devices") or []
        for pattern in hidden:
            self.hidden_devices_list.addItem(pattern)

        # Output
        self.output_dir_edit.setText(self.config.get("output", "directory"))

        fmt = self.config.get("output", "format")
        idx = self.format_combo.findData(fmt)
        if idx >= 0:
            self.format_combo.setCurrentIndex(idx)

        # Transcription
        model = self.config.get("transcription", "model_size")
        idx = self.model_combo.findData(model)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)

        device = self.config.get("transcription", "device")
        idx = self.device_combo.findData(device)
        if idx >= 0:
            self.device_combo.setCurrentIndex(idx)

        lang = self.config.get("transcription", "language")
        if lang:
            self.language_edit.setText(lang)

        self._on_device_changed(self.device_combo.currentIndex())

        min_dur = self.config.get("transcription", "min_duration")
        self.min_duration_spin.setValue(min_dur if min_dur else 0)

        batch_size = self.config.get("transcription", "batch_size")
        self.batch_size_spin.setValue(batch_size if batch_size else 1)
        self.live_cb.setChecked(bool(self.config.get("transcription", "live")))
        self.live_cb.setEnabled(self.device_combo.currentData() in ("intel_gpu", "cuda"))

        # Diarization
        self.diarization_enabled.setChecked(self.config.get("diarization", "enabled"))
        self.hf_token_edit.setText(self.config.get("diarization", "hf_token") or "")
        self.voice_profiles_cb.setChecked(bool(self.config.get("diarization", "voice_profiles")))

        min_spk = self.config.get("diarization", "min_speakers")
        self.min_speakers_spin.setValue(min_spk if min_spk else 0)

        max_spk = self.config.get("diarization", "max_speakers")
        self.max_speakers_spin.setValue(max_spk if max_spk else 0)

        # AI — load per-provider settings cache
        self._current_provider = None
        self._provider_settings = dict(self.config.get("ai", "provider_settings") or {})

        # Migrate: if there's an existing api_key but no provider_settings entry,
        # seed the current provider's settings from the flat fields
        provider = self.config.get("ai", "provider")
        if provider != "none" and provider not in self._provider_settings:
            self._provider_settings[provider] = {
                "api_key": self.config.get("ai", "api_key") or "",
                "model": self.config.get("ai", "model") or "",
                "local_model_path": self.config.get("ai", "local_model_path") or "",
            }

        idx = self.ai_provider_combo.findData(provider)
        if idx >= 0:
            self.ai_provider_combo.setCurrentIndex(idx)
        self.auto_summarize_cb.setChecked(self.config.get("ai", "auto_summarize"))
        self._on_ai_provider_changed(self.ai_provider_combo.currentIndex())

    def _save_and_close(self):
        # Intel GPU transcription needs OpenVINO GenAI, installed on demand.
        # Asked before any config.set(): set() writes to disk immediately, so
        # declining has to happen first to leave the settings untouched.
        if self.device_combo.currentData() == "intel_gpu":
            if not self._install_provider_package(
                "openvino", status_label=self.gpu_status_label,
                purpose="to transcribe on the Intel GPU",
            ):
                return

        self.config.set("general", "min_recording_length", self.min_recording_spin.value())
        self.config.set("general", "auto_record", self.auto_record_cb.isChecked())
        self.config.set(
            "general", "auto_record_threshold", self.auto_record_threshold_spin.value()
        )
        self.config.set("general", "auto_transcribe", self.auto_transcribe_cb.isChecked())
        self.config.set("general", "silence_auto_stop", self.silence_auto_stop_cb.isChecked())
        self.config.set("general", "silence_duration", self.silence_duration_spin.value())
        self.config.set("general", "meeting_end_prompt", self.meeting_end_prompt_cb.isChecked())
        self.config.set("audio", "mic_mute_on_start", self.mic_mute_on_start_cb.isChecked())
        self.config.set("audio", "follow_windows_mic_mute", self.follow_windows_mute_cb.isChecked())
        self.config.set("general", "minimize_to_tray", self.minimize_to_tray_cb.isChecked())
        self.config.set("general", "whats_new_show", self.whats_new_cb.isChecked())

        self.config.set("audio", "sample_rate", self.sample_rate_combo.currentData())
        self.config.set("audio", "channels", self.channels_combo.currentData())
        self.config.set("audio", "mic_count", self.mic_count_combo.currentData())

        hidden = []
        for i in range(self.hidden_devices_list.count()):
            hidden.append(self.hidden_devices_list.item(i).text())
        self.config.set("audio", "hidden_devices", hidden)
        self.config.set("output", "directory", self.output_dir_edit.text())
        self.config.set("output", "format", self.format_combo.currentData())
        self.config.set("transcription", "model_size", self.model_combo.currentData())
        self.config.set("transcription", "device", self.device_combo.currentData())

        lang = self.language_edit.text().strip()
        self.config.set("transcription", "language", lang if lang else None)
        self.config.set("transcription", "min_duration", self.min_duration_spin.value())
        self.config.set("transcription", "batch_size", self.batch_size_spin.value())
        self.config.set("transcription", "live", self.live_cb.isChecked())

        self.config.set("diarization", "enabled", self.diarization_enabled.isChecked())
        self.config.set("diarization", "hf_token", self.hf_token_edit.text().strip())

        min_spk = self.min_speakers_spin.value()
        self.config.set("diarization", "min_speakers", min_spk if min_spk > 0 else None)

        max_spk = self.max_speakers_spin.value()
        self.config.set("diarization", "max_speakers", max_spk if max_spk > 0 else None)
        self.config.set("diarization", "voice_profiles", self.voice_profiles_cb.isChecked())

        # AI — install package if needed before saving
        provider_type = self.ai_provider_combo.currentData()
        if provider_type != "none":
            if not self._install_provider_package(provider_type):
                return  # User cancelled install, don't save

        # Save current provider's fields into the cache before persisting
        self._save_current_provider_settings()

        self.config.set("ai", "provider", provider_type)
        # Set the flat fields to the active provider's values (used at runtime)
        active = self._provider_settings.get(provider_type, {})
        self.config.set("ai", "api_key", active.get("api_key", ""))
        self.config.set("ai", "model", active.get("model", ""))
        self.config.set("ai", "local_model_path", active.get("local_model_path", ""))
        self.config.set("ai", "auto_summarize", self.auto_summarize_cb.isChecked())
        # Persist all provider settings so switching back restores them
        self.config.set("ai", "provider_settings", self._provider_settings)
        # Last, so the keys saved above move to the chosen store once.
        self.config.set("general", "secret_store", self.secret_store_combo.currentData())

        self.config.save()
        self.accept()

    def _open_voice_profiles(self):
        from app.ui.voice_profiles_dialog import VoiceProfilesDialog
        VoiceProfilesDialog(parent=self).exec()

    def _open_setup_wizard(self):
        from app.ui.diarization_setup import DiarizationSetupWizard
        wizard = DiarizationSetupWizard(self.config, self)
        if wizard.exec():
            # Reload diarization settings after wizard saves
            self.diarization_enabled.setChecked(self.config.get("diarization", "enabled"))
            self.hf_token_edit.setText(self.config.get("diarization", "hf_token") or "")

    def _on_ai_provider_changed(self, index):
        # Save current provider's settings before switching
        self._save_current_provider_settings()

        provider = self.ai_provider_combo.currentData()
        self._current_provider = provider
        is_api = provider in ("claude", "openai", "grok", "gemini", "mistral", "groq")
        is_local = provider == "local"
        self.ai_api_key.setVisible(is_api)
        self.ai_api_key_label.setVisible(is_api)
        self.ai_local_path.setVisible(is_local)
        self.ai_local_browse.setVisible(is_local)
        self.ai_local_label.setVisible(is_local)
        self.ai_model.clear()
        if provider == "claude":
            self.ai_model.addItems(["claude-sonnet-4-6", "claude-haiku-4-5-20251001", "claude-opus-4-6"])
        elif provider == "openai":
            self.ai_model.addItems(["gpt-4o", "gpt-4o-mini", "gpt-4.1"])
        elif provider == "grok":
            self.ai_model.addItems(["grok-3", "grok-3-mini", "grok-2"])
        elif provider == "gemini":
            self.ai_model.addItems(["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"])
        elif provider == "mistral":
            self.ai_model.addItems(["mistral-large-latest", "mistral-medium-latest", "mistral-small-latest"])
        elif provider == "groq":
            # Groq shut down llama-3.3-70b-versatile / llama-3.1-8b-instant on
            # 2026-08-16 (free + developer tier). Production text models only;
            # the combo is editable, so any newer ID can be typed in.
            self.ai_model.addItems([
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
                "qwen/qwen3.6-27b",
            ])
        elif provider == "local":
            self.ai_model.addItem("(set path below)")

        # Restore this provider's saved settings
        self._restore_provider_settings(provider)

        # Check if package is installed
        self._check_provider_package(provider)

    def _save_current_provider_settings(self):
        """Save the current provider's API key, model, and local path to the in-memory cache."""
        prev = getattr(self, "_current_provider", None)
        if not prev or prev == "none":
            return
        self._provider_settings[prev] = {
            "api_key": self.ai_api_key.text(),
            "model": self.ai_model.currentText(),
            "local_model_path": self.ai_local_path.text(),
        }

    def _restore_provider_settings(self, provider):
        """Restore a provider's saved API key, model, and local path."""
        saved = self._provider_settings.get(provider, {})
        self.ai_api_key.setText(saved.get("api_key", ""))
        self.ai_local_path.setText(saved.get("local_model_path", ""))
        saved_model = saved.get("model", "")
        if saved_model:
            idx = self.ai_model.findText(saved_model)
            if idx >= 0:
                self.ai_model.setCurrentIndex(idx)
            else:
                self.ai_model.setEditText(saved_model)
        self._update_api_key_status()

    def _update_api_key_status(self):
        """Show a status indicator for whether an API key is configured."""
        provider = self.ai_provider_combo.currentData()
        is_api = provider in ("claude", "openai", "grok", "gemini", "mistral", "groq")
        if not is_api:
            self.ai_key_status.setVisible(False)
            return
        if self.ai_api_key.text():
            masked = self.ai_api_key.text()[:4] + "..." + self.ai_api_key.text()[-4:]
            self.ai_key_status.setText(
                f'<span style="color: #a6e3a1;">API key configured ({masked})</span>'
            )
        else:
            self.ai_key_status.setText(
                '<span style="color: #fab387;">No API key set</span>'
            )
        self.ai_key_status.setVisible(True)

    def _on_device_changed(self, index):
        device = self.device_combo.currentData()
        if hasattr(self, "live_cb"):
            self.live_cb.setEnabled(device in ("intel_gpu", "cuda"))
        if device == "intel_gpu":
            self._show_intel_gpu_status()
            return
        if device != "cuda":
            self.gpu_status_label.setVisible(False)
            return

        self.gpu_status_label.setText(
            '<span style="color: #a6adc8;">Checking GPU...</span>'
        )
        self.gpu_status_label.setVisible(True)

        import threading
        def _detect():
            from app.utils.dependency_checker import DependencyChecker
            info = DependencyChecker.detect_gpu_cuda()
            self._gpu_result.emit("cuda", info)
        threading.Thread(target=_detect, daemon=True).start()

    def _on_gpu_result(self, kind, info):
        if kind == "cuda":
            self._show_cuda_result(info)
        else:
            self._show_intel_gpu_result(info)

    def _show_cuda_result(self, info):
        if info["torch_has_cuda"]:
            self.gpu_status_label.setText(
                f'<span style="color: #a6e3a1;">&#x2705; {info["gpu_name"]} ready '
                f'(CUDA {info["cuda_version"]})</span>'
            )
        elif info["has_nvidia_gpu"]:
            self.gpu_status_label.setText(
                f'<span style="color: #fab387;">&#x26a0;&#xfe0f; {info["gpu_name"]} detected but '
                f'PyTorch is CPU-only.<br>'
                f'To enable GPU acceleration, run in your terminal:<br>'
                f'<code>pip install torch torchaudio --index-url '
                f'https://download.pytorch.org/whl/cu126</code><br>'
                f'Then restart TalkTrack. Until then, transcription will use CPU.</span>'
            )
        else:
            self.gpu_status_label.setText(
                '<span style="color: #f38ba8;">&#x274c; No NVIDIA GPU detected. '
                'CUDA requires an NVIDIA graphics card.</span>'
            )
        self.gpu_status_label.setVisible(True)

    def _show_intel_gpu_status(self):
        self.gpu_status_label.setText(
            '<span style="color: #a6adc8;">Checking GPU...</span>'
        )
        self.gpu_status_label.setVisible(True)

        import threading
        def _detect():
            from app.transcription.openvino_whisper import detect_intel_gpu
            info = detect_intel_gpu()
            self._gpu_result.emit("intel_gpu", info)
        threading.Thread(target=_detect, daemon=True).start()

    def _show_intel_gpu_result(self, info):
        if not info["installed"]:
            self.gpu_status_label.setText(
                '<span style="color: #fab387;">OpenVINO GenAI is not installed. '
                'It will be installed when you save (about 90 MB download).</span>'
            )
        elif info["gpu_name"]:
            self.gpu_status_label.setText(
                f'<span style="color: #a6e3a1;">&#x2705; {info["gpu_name"]} ready '
                f'(OpenVINO {info["version"]}). The first transcription downloads '
                f'the model and prepares it for the GPU.</span>'
            )
        else:
            self.gpu_status_label.setText(
                '<span style="color: #f38ba8;">&#x274c; OpenVINO found no Intel GPU. '
                'Transcription will fall back to CPU.</span>'
            )
        self.gpu_status_label.setVisible(True)

    def _check_provider_package(self, provider):
        """Show install status for the selected provider's package."""
        if provider == "none":
            self.ai_package_label.setVisible(False)
            return

        from app.utils import package_installer
        info = package_installer.get_package_info(provider)
        if info is None:
            self.ai_package_label.setVisible(False)
            return

        pip_package, display_name = info
        state, _detail = package_installer.check_package(provider)
        if state == "ok":
            self.ai_package_label.setText(
                f'<span style="color: #a6e3a1;">{display_name} is installed.</span>'
            )
        elif state == "damaged":
            self.ai_package_label.setText(
                f'<span style="color: #f38ba8;">{display_name} is installed but broken. '
                f'It will be repaired when you test the connection or save.</span>'
            )
        else:
            self.ai_package_label.setText(
                f'<span style="color: #fab387;">{display_name} is not installed. '
                f'It will be installed automatically when you test the connection or save.</span>'
            )
        self.ai_package_label.setVisible(True)

    def _install_provider_package(self, provider, status_label=None, purpose="for this provider"):
        """Install the required package for a provider. Returns True if ready."""
        if status_label is None:
            status_label = self.ai_package_label
        from app.utils import package_installer
        state, detail = package_installer.check_package(provider)
        if state == "ok":
            return True

        info = package_installer.get_package_info(provider)
        if info is None:
            return True

        pip_package, display_name = info
        damaged = state == "damaged"
        if damaged:
            title = "Repair Required Package"
            text = (f"The {display_name} package is installed but broken:\n{detail}\n\n"
                    f"Package: {pip_package}\n\n"
                    f"Reinstall it now?")
        else:
            title = "Install Required Package"
            text = (f"The {display_name} package is required {purpose}.\n\n"
                    f"Package: {pip_package}\n\n"
                    f"Install it now?")
        reply = QMessageBox.question(
            self, title, text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return False

        status_label.setText(
            f'<span style="color: #89b4fa;">Installing {display_name}...</span>'
        )
        status_label.setVisible(True)
        QApplication.processEvents()

        success, output = package_installer.install_package(
            pip_package, force_reinstall=damaged
        )
        if success:
            status_label.setText(
                f'<span style="color: #a6e3a1;">{display_name} installed successfully.</span>'
            )
            return True
        else:
            QMessageBox.critical(
                self, "Installation Failed",
                f"Failed to install {pip_package}:\n\n{output[:500]}"
            )
            status_label.setText(
                f'<span style="color: #f38ba8;">Installation failed.</span>'
            )
            return False

    def _browse_local_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Model File", "", "GGUF Files (*.gguf);;All Files (*)"
        )
        if path:
            self.ai_local_path.setText(path)

    def _test_ai_connection(self):
        provider_type = self.ai_provider_combo.currentData()
        if provider_type == "none":
            QMessageBox.information(self, "AI", "No provider selected.")
            return

        # Install package if needed
        if not self._install_provider_package(provider_type):
            return

        from app.ai.provider_factory import create_provider
        config = {
            "provider": provider_type,
            "api_key": self.ai_api_key.text(),
            "model": self.ai_model.currentText(),
            "local_model_path": self.ai_local_path.text(),
        }
        try:
            provider = create_provider(config)
            if provider is None:
                QMessageBox.information(self, "AI", "No provider selected.")
                return
            # Call complete() directly (not test_connection, which swallows
            # the exception) so the real auth/model error reaches the dialog.
            result = provider.complete("Say 'ok'.", "")
            if result:
                QMessageBox.information(self, "AI", "Connection successful!")
            else:
                QMessageBox.warning(self, "AI", "Connection failed: empty response.")
        except Exception as e:
            QMessageBox.critical(self, "AI Error", str(e))

    def _add_hidden_device(self):
        text = self.hidden_device_input.text().strip()
        if not text:
            return
        # Avoid duplicates
        for i in range(self.hidden_devices_list.count()):
            if self.hidden_devices_list.item(i).text().lower() == text.lower():
                return
        self.hidden_devices_list.addItem(text)
        self.hidden_device_input.clear()

    def _remove_hidden_device(self):
        for item in self.hidden_devices_list.selectedItems():
            self.hidden_devices_list.takeItem(self.hidden_devices_list.row(item))

    def _browse_output_dir(self):
        directory = QFileDialog.getExistingDirectory(
            self, "Select Output Directory", self.output_dir_edit.text()
        )
        if directory:
            self.output_dir_edit.setText(directory)
