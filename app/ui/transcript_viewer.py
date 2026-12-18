"""Transcript viewer with interactive segment editing, playback, and speaker naming."""
from pathlib import Path

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QProgressBar, QFileDialog, QScrollArea, QCheckBox,
    QApplication, QToolTip,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QShortcut, QKeySequence

from app.transcription.transcriber import TranscriptResult, TranscriptSegment
from app.ui.transcript_search_bar import TranscriptSearchBar


# Speaker colors for visual distinction — shared constant
SPEAKER_COLORS = [
    "#89b4fa",  # blue
    "#a6e3a1",  # green
    "#fab387",  # peach
    "#f5c2e7",  # pink
    "#94e2d5",  # teal
    "#f9e2af",  # yellow
    "#cba6f7",  # mauve
    "#f38ba8",  # red
]

_INITIAL_BATCH = 50
_BATCH_SIZE = 50


def next_selection(selected, anchor, index, ctrl=False, shift=False):
    """Selection after a click on row `index`, as (rows, anchor).

    Ctrl toggles the row, Shift takes the range from the anchor (the last row
    clicked without Shift), and a plain click clears the selection.
    """
    if shift and anchor >= 0:
        rows = set(range(min(anchor, index), max(anchor, index) + 1))
        return (selected | rows if ctrl else rows), anchor
    if ctrl or shift:
        return selected ^ {index}, index
    return set(), index


class TranscriptViewer(QWidget):
    """Displays transcription results with interactive segments.

    Features:
    - Per-segment play buttons for audio clip playback
    - Inline text editing with undo (original_text preservation)
    - Speaker name panel for mapping IDs to friendly names
    - Export to TXT, SRT, JSON with speaker names
    """

    transcribe_requested = pyqtSignal(str)  # audio file path
    cancel_requested = pyqtSignal()         # emitted when cancel button clicked
    transcript_changed = pyqtSignal()       # emitted when text or names change
    speaker_names_changed = pyqtSignal(dict)  # emitted when speaker names change
    speaker_reassigned = pyqtSignal()       # a line was moved to another speaker
    rows_built = pyqtSignal()               # the last batch of rows was built

    def __init__(self, config=None, parent=None):
        super().__init__(parent)
        self._config = config
        self._transcript = None
        self._speaker_colors = {}
        self._speaker_names = {}
        self._segment_widgets = []
        self._audio_path = None
        self._player = None
        self._playing_index = -1
        self._continuous_play = False
        self._user_scrolled = False  # True when user manually scrolled during playback
        self._programmatic_scroll = False  # guard to ignore our own scrolls
        self._jump_speaker = None  # speaker whose turns the Speakers panel is walking
        self._jump_index = -1  # segment last jumped to from the Speakers panel
        self._flash_index = -1  # segment briefly highlighted after that jump
        # True while diarization is still labelling the shown transcript: it
        # sets .speaker on these segments and would undo a reassignment (#162).
        self.speakers_pending = False
        self._selected = set()      # indices of Ctrl/Shift-selected rows (#167)
        self._select_anchor = -1
        self._build_queue = []
        self._build_timer = QTimer(self)
        self._build_timer.setSingleShot(True)
        self._build_timer.timeout.connect(self._build_next_batch)
        self._loading_label = None
        self._total_segments = 0
        self._position_timer = QTimer(self)
        self._position_timer.setInterval(50)
        self._position_timer.timeout.connect(self._on_position_tick)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Header row: title + transcribe button
        header = QHBoxLayout()
        title = QLabel("Transcript")
        title.setObjectName("sectionHeader")
        header.addWidget(title)
        header.addStretch()

        self.transcribe_btn = QPushButton("Transcribe")
        self.transcribe_btn.setEnabled(False)
        self.transcribe_btn.clicked.connect(self._on_transcribe_clicked)
        header.addWidget(self.transcribe_btn)

        layout.addLayout(header)

        # Progress row (bar + cancel button)
        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # indeterminate
        self.progress_bar.hide()
        progress_row.addWidget(self.progress_bar)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setFixedWidth(70)
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        progress_row.addWidget(self.cancel_btn)
        layout.addLayout(progress_row)

        self.status_label = QLabel("")
        self.status_label.hide()
        layout.addWidget(self.status_label)

        # Speaker name panel
        from app.ui.speaker_name_panel import SpeakerNamePanel
        self.speaker_panel = SpeakerNamePanel(config=self._config)
        self.speaker_panel.names_changed.connect(self._on_speaker_names_changed)
        self.speaker_panel.jump_requested.connect(self._jump_to_speaker)
        layout.addWidget(self.speaker_panel)

        # Find/replace bar
        self.search_bar = TranscriptSearchBar()
        self.search_bar.navigate_to_match.connect(self._highlight_match)
        self.search_bar.replace_requested.connect(self._replace_match)
        layout.addWidget(self.search_bar)

        # Ctrl+F shortcut
        find_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        find_shortcut.activated.connect(self._show_search)

        # Scroll area for segment widgets
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet(
            "QScrollArea { border: 1px solid #313244; border-radius: 6px; "
            "background-color: #181825; }"
        )

        self._segments_container = QWidget()
        # Labels paint their own background, so a selected row (#167) is
        # tinted here; the row itself only draws the outline.
        self._segments_container.setStyleSheet(
            "* { background-color: #181825; }"
            ' SegmentWidget[selected="true"] QLabel { background-color: #2a3147; }'
        )
        self._segments_layout = QVBoxLayout(self._segments_container)
        self._segments_layout.setContentsMargins(8, 8, 8, 8)
        self._segments_layout.setSpacing(2)
        self._segments_layout.addStretch()

        self.scroll_area.setWidget(self._segments_container)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self._on_scroll)

        # Placeholder text
        self._placeholder = QLabel(
            "Transcript will appear here after recording and transcription..."
        )
        self._placeholder.setStyleSheet("color: #585b70; padding: 20px;")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._segments_layout.insertWidget(0, self._placeholder)

        layout.addWidget(self.scroll_area, 1)

        # Bottom row: play all + export buttons
        export_row = QHBoxLayout()

        self.play_all_btn = QPushButton("\u25b6 Play All")
        self.play_all_btn.setEnabled(False)
        self.play_all_btn.setFixedWidth(90)
        self.play_all_btn.clicked.connect(self._on_play_all_clicked)
        export_row.addWidget(self.play_all_btn)

        self.continue_from_cb = QCheckBox("Continue playing")
        self.continue_from_cb.setChecked(True)
        self.continue_from_cb.setToolTip(
            "When checked, clicking a segment's play button\n"
            "will continue playing all segments from that point."
        )
        self.continue_from_cb.setStyleSheet("color: #a6adc8; font-size: 12px;")
        self.continue_from_cb.toggled.connect(self._on_continue_toggled)
        export_row.addWidget(self.continue_from_cb)

        export_row.addStretch()

        self.copy_all_btn = QPushButton("Copy All")
        self.copy_all_btn.setEnabled(False)
        self.copy_all_btn.setToolTip(
            "Copy the entire transcript to the clipboard as plain text\n"
            "(speakers + text, no timestamps)."
        )
        self.copy_all_btn.clicked.connect(self._on_copy_all_clicked)
        export_row.addWidget(self.copy_all_btn)

        self.export_txt_btn = QPushButton("Export TXT")
        self.export_txt_btn.setEnabled(False)
        self.export_txt_btn.clicked.connect(lambda: self._export("txt"))
        export_row.addWidget(self.export_txt_btn)

        self.export_srt_btn = QPushButton("Export SRT")
        self.export_srt_btn.setEnabled(False)
        self.export_srt_btn.clicked.connect(lambda: self._export("srt"))
        export_row.addWidget(self.export_srt_btn)

        layout.addLayout(export_row)

    def _ensure_player(self):
        """Lazily create the SegmentPlayer."""
        if self._player is None:
            from app.audio.segment_player import SegmentPlayer
            self._player = SegmentPlayer(self)
            self._player.playback_finished.connect(self._on_playback_finished)

    def set_audio_path(self, path):
        self._audio_path = path
        self.transcribe_btn.setEnabled(path is not None)
        if self._player:
            self._player.stop()
            self._player.clear_cache()

    def set_speaker_names(self, names):
        """Set speaker names from loaded speaker_names.json."""
        self._speaker_names = dict(names) if names else {}

    def _on_transcribe_clicked(self):
        if self._audio_path:
            self.transcribe_requested.emit(self._audio_path)

    def show_progress(self, message):
        self.progress_bar.show()
        self.cancel_btn.show()
        self.status_label.setText(message)
        self.status_label.show()

    def hide_progress(self):
        self.progress_bar.hide()
        self.cancel_btn.hide()
        self.status_label.hide()

    def _on_cancel_clicked(self):
        self.cancel_requested.emit()

    def display_transcript(self, transcript, speaker_names=None, voice_matches=None):
        """Render transcript with interactive segment widgets.

        Builds the first _INITIAL_BATCH rows synchronously, then the rest in
        timer batches so the UI stays responsive on long transcripts (#122).

        voice_matches: {speaker_id: {"name", "score"}} names auto-filled from
        voice profiles, flagged in the speaker panel until edited (#128).
        """
        self._transcript = transcript
        self.speakers_pending = False
        self._selected = set()
        self._select_anchor = -1
        if speaker_names is not None:
            self._speaker_names = dict(speaker_names)

        # Stop any playing audio
        if self._player:
            self._player.stop()
        self._playing_index = -1

        # Cancel any in-progress batch build
        self._build_timer.stop()
        self._build_queue = []

        self._assign_speaker_colors()

        # Clear existing segment widgets
        self._jump_speaker = None
        self._jump_index = -1
        self._flash_index = -1
        self._segment_widgets.clear()
        if self._loading_label is not None:
            self._loading_label = None
        while self._segments_layout.count():
            item = self._segments_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Build segment widgets in batches
        segments = transcript.segments
        self._total_segments = len(segments)

        initial = min(_INITIAL_BATCH, len(segments))
        for i in range(initial):
            self._build_segment_widget(i, segments[i])

        if initial < len(segments):
            self._build_queue = list(range(initial, len(segments)))
            self._loading_label = QLabel(
                f"Loading segments {initial}/{self._total_segments}..."
            )
            self._loading_label.setStyleSheet("color: #6c7086; padding: 8px;")
            self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._segments_layout.addWidget(self._loading_label)
            self._build_timer.start(0)
        else:
            self._segments_layout.addStretch()

        # Update speaker panel
        self.speaker_panel.set_speakers(
            transcript.segments, self._speaker_names, voice_matches=voice_matches
        )

        # Enable export and playback buttons
        self.copy_all_btn.setEnabled(True)
        self.export_txt_btn.setEnabled(True)
        self.export_srt_btn.setEnabled(True)
        self.play_all_btn.setEnabled(self._audio_path is not None)

    def _assign_speaker_colors(self):
        speakers = sorted(set(s.speaker for s in self._transcript.segments if s.speaker))
        self._speaker_colors = {
            speaker: SPEAKER_COLORS[i % len(SPEAKER_COLORS)]
            for i, speaker in enumerate(speakers)
        }

    def _build_segment_widget(self, i, seg):
        """Create one SegmentWidget, wire signals, append to layout."""
        from app.ui.segment_widget import SegmentWidget

        color = self._speaker_colors.get(seg.speaker, "#cdd6f4")
        name = self._speaker_names.get(seg.speaker, "")
        widget = SegmentWidget(
            index=i, segment=seg, speaker_color=color,
            speaker_name=name, parent=self._segments_container,
        )
        widget.play_requested.connect(self._on_play_requested)
        widget.stop_requested.connect(self._on_stop_requested)
        widget.text_edited.connect(self._on_text_edited)
        widget.text_reverted.connect(self._on_text_reverted)
        widget.speaker_clicked.connect(self._on_speaker_label_clicked)
        widget.menu_requested.connect(self._add_speaker_menu)
        widget.row_clicked.connect(self._on_row_clicked)
        self._segment_widgets.append(widget)
        self._segments_layout.addWidget(widget)

    def _build_next_batch(self):
        """Build the next batch of segment widgets (timer callback)."""
        if not self._build_queue or not self._transcript:
            return
        if self._loading_label is not None:
            self._segments_layout.removeWidget(self._loading_label)

        segments = self._transcript.segments
        batch = self._build_queue[:_BATCH_SIZE]
        self._build_queue = self._build_queue[len(batch):]

        for i in batch:
            self._build_segment_widget(i, segments[i])

        if self._build_queue:
            built = len(self._segment_widgets)
            self._loading_label.setText(
                f"Loading segments {built}/{self._total_segments}..."
            )
            self._segments_layout.addWidget(self._loading_label)
            self._build_timer.start(0)
        else:
            if self._loading_label is not None:
                self._loading_label.deleteLater()
                self._loading_label = None
            self._segments_layout.addStretch()
            self.rows_built.emit()

    def is_building(self):
        """True while rows are still being added in timer batches."""
        return bool(self._build_queue)

    def _ensure_all_rows_built(self):
        """Force-build all remaining rows synchronously.

        Called when an operation needs a widget that hasn't been created yet
        (e.g. search navigating to a late segment, speaker jump).
        """
        if not self._build_queue:
            return
        self._build_timer.stop()
        if self._loading_label is not None:
            self._segments_layout.removeWidget(self._loading_label)
        segments = self._transcript.segments
        for i in self._build_queue:
            self._build_segment_widget(i, segments[i])
        self._build_queue = []
        if self._loading_label is not None:
            self._loading_label.deleteLater()
            self._loading_label = None
        self._segments_layout.addStretch()
        self.rows_built.emit()

    def clear(self):
        """Clear all transcript data and reset to empty state."""
        self._build_timer.stop()
        self._build_queue = []
        if self._loading_label is not None:
            self._loading_label = None
        if self._player:
            self._player.stop()
        self._playing_index = -1
        self._transcript = None
        self.speakers_pending = False
        self._selected = set()
        self._select_anchor = -1
        self._speaker_colors = {}
        self._speaker_names = {}
        self._audio_path = None

        # Remove segment widgets
        self._jump_speaker = None
        self._jump_index = -1
        self._flash_index = -1
        self._segment_widgets.clear()
        while self._segments_layout.count():
            item = self._segments_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Restore placeholder
        self._placeholder = QLabel(
            "Transcript will appear here after recording and transcription..."
        )
        self._placeholder.setStyleSheet("color: #585b70; padding: 20px;")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._segments_layout.addWidget(self._placeholder)
        self._segments_layout.addStretch()

        # Disable export, playback, and transcribe buttons
        self.copy_all_btn.setEnabled(False)
        self.export_txt_btn.setEnabled(False)
        self.export_srt_btn.setEnabled(False)
        self.play_all_btn.setEnabled(False)
        self.transcribe_btn.setEnabled(False)
        self._stop_continuous_play()

        # Clear speaker panel
        self.speaker_panel.set_speakers([], {})

    def get_speaker_count(self):
        """Return number of unique speakers in current transcript."""
        if not self._transcript:
            return 0
        return len(set(s.speaker for s in self._transcript.segments if s.speaker))

    # --- Audio playback ---

    def _on_play_all_clicked(self):
        if self._continuous_play:
            self._stop_continuous_play()
            return
        if not self._audio_path or not self._transcript:
            return
        self._start_continuous_play(0)

    def _on_continue_toggled(self, checked):
        """Disabling 'Continue playing' mid-playback stops the continuous advance.

        Without this, unchecking the box while audio is playing did nothing —
        playback kept advancing because _on_playback_finished only looked at the
        _continuous_play flag, not the checkbox state.
        """
        if not checked and self._continuous_play:
            self._stop_continuous_play()

    def _start_continuous_play(self, from_index):
        """Play one unbroken audio stream from from_index to end of transcript."""
        if not self._audio_path or not self._transcript:
            return
        segments = self._transcript.segments
        if from_index >= len(segments):
            return
        self._ensure_player()
        self._continuous_play = True
        self._user_scrolled = False
        self._playing_index = from_index
        self.play_all_btn.setText("\u23f9 Stop")
        start = segments[from_index].start
        end = segments[-1].end
        self._player.play_range(self._audio_path, start, end)
        self._segment_widgets[from_index].set_playing(True)
        self._set_highlight(from_index)
        self._scroll_to_segment(from_index)
        self._position_timer.start()

    def _stop_continuous_play(self):
        """Stop continuous playback."""
        self._continuous_play = False
        self._user_scrolled = False
        self._position_timer.stop()
        self.play_all_btn.setText("\u25b6 Play All")
        if self._player:
            self._player.stop()
        self._clear_highlight()
        self._playing_index = -1

    def _on_scroll(self):
        """Track user-initiated scrolling during continuous playback."""
        if self._continuous_play and not self._programmatic_scroll:
            self._user_scrolled = True

    def _play_segment_at(self, index):
        """Play a specific segment and highlight it."""
        if not self._audio_path or not self._transcript:
            return
        if index >= len(self._transcript.segments):
            self._stop_continuous_play()
            return

        self._ensure_player()
        self._clear_highlight()

        seg = self._transcript.segments[index]
        self._player.play_segment(self._audio_path, seg.start, seg.end)
        self._playing_index = index
        self._segment_widgets[index].set_playing(True)
        self._set_highlight(index)
        self._scroll_to_segment(index)

    def _scroll_to_segment(self, index):
        if not (self._continuous_play and self._user_scrolled):
            self._programmatic_scroll = True
            self.scroll_area.ensureWidgetVisible(self._segment_widgets[index], 50, 50)
            self._programmatic_scroll = False

    def _on_position_tick(self):
        """Advance the highlight to match the current playback position."""
        if not self._player or not self._transcript:
            return
        pos = self._player.current_position()
        if pos is None:
            return
        segments = self._transcript.segments
        new_index = self._playing_index
        while (new_index + 1 < len(segments)
               and pos >= segments[new_index + 1].start):
            new_index += 1
        if new_index != self._playing_index:
            if new_index >= len(self._segment_widgets):
                self._ensure_all_rows_built()
            self._clear_highlight()
            self._playing_index = new_index
            self._segment_widgets[new_index].set_playing(True)
            self._set_highlight(new_index)
            self._scroll_to_segment(new_index)

    def _set_highlight(self, index):
        """Highlight the currently playing segment."""
        if 0 <= index < len(self._segment_widgets):
            self._segment_widgets[index].setStyleSheet(
                "background-color: #313244; border-radius: 4px;"
            )

    def _clear_highlight(self):
        """Remove highlight from all segments."""
        if self._playing_index >= 0 and self._playing_index < len(self._segment_widgets):
            self._segment_widgets[self._playing_index].setStyleSheet("")
            self._segment_widgets[self._playing_index].set_playing(False)

    def _on_play_requested(self, index):
        if not self._audio_path:
            return
        self._ensure_player()

        # Clicking during continuous play restarts the range from that segment
        if self._continuous_play:
            self._stop_continuous_play()
            self._start_continuous_play(index)
            return

        # "Continue from here" checkbox: start continuous play from this segment
        if self.continue_from_cb.isChecked():
            self._clear_highlight()
            self._start_continuous_play(index)
            return

        # Single segment playback
        self._clear_highlight()

        seg = self._transcript.segments[index]
        self._player.play_segment(self._audio_path, seg.start, seg.end)
        self._playing_index = index
        self._segment_widgets[index].set_playing(True)

    def _on_stop_requested(self):
        if self._continuous_play:
            self._stop_continuous_play()
            return
        if self._player:
            self._player.stop()
        self._clear_highlight()
        self._playing_index = -1

    def _on_playback_finished(self):
        if self._continuous_play:
            self._stop_continuous_play()
            return

        self._clear_highlight()
        self._playing_index = -1

    # --- Text editing ---

    def _on_text_edited(self, index, new_text):
        seg = self._transcript.segments[index]
        if not seg.original_text:
            seg.original_text = seg.text
        seg.text = new_text
        self.transcript_changed.emit()

    def _on_text_reverted(self, index):
        seg = self._transcript.segments[index]
        if seg.original_text:
            seg.text = seg.original_text
            seg.original_text = ""
        self.transcript_changed.emit()

    # --- Speaker names ---

    def _on_speaker_names_changed(self, names):
        self._speaker_names = names
        for widget in self._segment_widgets:
            widget.update_speaker(names)
        self.speaker_names_changed.emit(names)

    def _on_speaker_label_clicked(self, speaker_id):
        self.speaker_panel.focus_speaker(speaker_id)

    # --- Reassigning a line to another speaker (#162) ---

    def _on_row_clicked(self, index, ctrl, shift):
        selected, self._select_anchor = next_selection(
            self._selected, self._select_anchor, index, ctrl=ctrl, shift=shift
        )
        self._set_selection(selected)

    def _set_selection(self, selected):
        for i in self._selected ^ selected:
            if i < len(self._segment_widgets):
                self._segment_widgets[i].set_selected(i in selected)
        self._selected = selected

    def _menu_targets(self, index):
        """Lines a row's context menu acts on: the selection when the row is
        part of it, otherwise that row alone (and the selection is dropped)."""
        if index in self._selected:
            return sorted(self._selected)
        self._set_selection(set())
        return [index]

    def _add_speaker_menu(self, index, menu):
        """Add "Assign Speaker" to a row's context menu."""
        from app.ui.segment_widget import _display_speaker

        targets = self._menu_targets(index)
        title = "Assign Speaker"
        if len(targets) > 1:
            title = f"Assign Speaker ({len(targets)} lines)"
        submenu = menu.addMenu(title)
        if self.speakers_pending:
            submenu.setTitle("Assign Speaker (after speakers are identified)")
            submenu.setEnabled(False)
            return
        segs = [self._transcript.segments[i] for i in targets]
        for speaker_id in sorted(self._speaker_colors):
            name = _display_speaker(speaker_id, self._speaker_names)
            label = name if name == speaker_id else f"{name} ({speaker_id})"
            action = submenu.addAction(label)
            action.setCheckable(True)
            action.setChecked(all(seg.speaker == speaker_id for seg in segs))
            action.triggered.connect(
                lambda _checked=False, sid=speaker_id: self._reassign_speakers(targets, sid)
            )
        submenu.addSeparator()
        submenu.addAction("New speaker").triggered.connect(
            lambda _checked=False: self._assign_new_speaker(targets)
        )
        detected = {seg.original_speaker for seg in segs if seg.original_speaker}
        if detected:
            label = "Revert to detected speaker"
            if len(detected) == 1:
                name = _display_speaker(next(iter(detected)), self._speaker_names)
                label = f"{label} ({name})"
            submenu.addAction(label).triggered.connect(
                lambda _checked=False: self._reassign_speakers(targets, None)
            )

    def _assign_new_speaker(self, indices):
        """Move lines to a speaker diarization did not find."""
        from app.ui.speaker_name_panel import new_speaker_id

        taken = set(self._speaker_names)
        for seg in self._transcript.segments:
            taken.update((seg.speaker, seg.original_speaker))
        self._reassign_speakers(indices, new_speaker_id(taken))

    def _reassign_speakers(self, indices, speaker_id):
        """Move lines to speaker_id, or each back to its detected speaker
        when speaker_id is None. One refresh and one save for all of them."""
        if self.speakers_pending:
            return
        changed = False
        for index in indices:
            seg = self._transcript.segments[index]
            target = seg.original_speaker if speaker_id is None else speaker_id
            if target is not None and seg.reassign_speaker(target):
                changed = True
        if not changed:
            return
        self._refresh_speakers()
        self.transcript_changed.emit()
        self.speaker_reassigned.emit()

    def _refresh_speakers(self):
        """Bring rows and the Speakers panel in line with the segments' speakers.

        Lighter than display_transcript: rows keep their edit history and the
        view keeps its scroll position.
        """
        self._assign_speaker_colors()
        for widget in self._segment_widgets:
            widget.update_speaker(
                self._speaker_names,
                self._speaker_colors.get(widget._segment.speaker, "#cdd6f4"),
            )
        self.speaker_panel.set_speakers(
            self._transcript.segments, self._speaker_names,
            voice_matches=self.speaker_panel._voice_matches,
        )
        self._jump_speaker = None
        self._jump_index = -1

    def _jump_to_speaker(self, speaker_id):
        """Scroll to the speaker's next turn; repeated clicks walk through them."""
        from app.ui.speaker_name_panel import next_turn, speaker_turns

        if not self._transcript or not self._segment_widgets:
            return
        self._ensure_all_rows_built()
        turns = speaker_turns(self._transcript.segments, speaker_id)
        # Another speaker starts from their first turn: that is the one that
        # is hard to find when someone barely spoke.
        after = self._jump_index if speaker_id == self._jump_speaker else -1
        found = next_turn(turns, after)
        if found is None:
            return
        index, position = found
        self._jump_speaker = speaker_id
        self._jump_index = index
        self.speaker_panel.set_turn_position(speaker_id, position, len(turns))

        widget = self._segment_widgets[index]
        self._programmatic_scroll = True
        # Put the turn near the top, with the line before it for context.
        self.scroll_area.verticalScrollBar().setValue(max(0, widget.y() - 40))
        self._programmatic_scroll = False
        self._flash_segment(index)

    def _flash_segment(self, index):
        """Highlight a segment for a moment so the eye finds it after a jump."""
        self._unflash()
        if index == self._playing_index:
            return  # already highlighted by playback
        self._flash_index = index
        self._segment_widgets[index].setStyleSheet(
            "background-color: #45475a; border-radius: 4px;"
        )
        QTimer.singleShot(1500, lambda i=index: self._unflash(i))

    def _unflash(self, index=None):
        if self._flash_index < 0 or (index is not None and index != self._flash_index):
            return
        if self._flash_index < len(self._segment_widgets) and self._flash_index != self._playing_index:
            self._segment_widgets[self._flash_index].setStyleSheet("")
        self._flash_index = -1

    # --- Find/replace ---

    def _show_search(self):
        texts = [seg.text for seg in self._transcript.segments] if self._transcript else []
        self.search_bar.set_texts(texts)
        self.search_bar.show_bar()

    def _highlight_match(self, seg_idx, start, end):
        if seg_idx >= len(self._segment_widgets):
            self._ensure_all_rows_built()
        if 0 <= seg_idx < len(self._segment_widgets):
            widget = self._segment_widgets[seg_idx]
            self.scroll_area.ensureWidgetVisible(widget)
            widget.highlight_match(start, end)

    def _replace_match(self, seg_idx, new_text, start, end):
        if seg_idx >= len(self._segment_widgets):
            self._ensure_all_rows_built()
        if 0 <= seg_idx < len(self._segment_widgets):
            seg = self._transcript.segments[seg_idx]
            updated = seg.text[:start] + new_text + seg.text[end:]
            self._segment_widgets[seg_idx]._history.push(updated)
            self._segment_widgets[seg_idx].text_label.setText(updated)
            self._segment_widgets[seg_idx].edit_indicator.setVisible(
                self._segment_widgets[seg_idx]._history.is_modified()
            )
            seg.text = updated
            self.transcript_changed.emit()
            texts = [s.text for s in self._transcript.segments]
            self.search_bar.set_texts(texts)

    # --- Export ---

    def _export(self, format_type):
        if not self._transcript:
            return

        filters = {
            "txt": "Text Files (*.txt)",
            "srt": "SRT Subtitle Files (*.srt)",
        }

        path, _ = QFileDialog.getSaveFileName(
            self, "Export Transcript", "", filters[format_type]
        )

        if not path:
            return

        names = self._speaker_names

        if format_type == "txt":
            content = self._transcript.to_text(speaker_names=names)
        elif format_type == "srt":
            content = self._transcript.to_srt(speaker_names=names)

        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def _on_copy_all_clicked(self):
        if not self._transcript or not self._transcript.segments:
            return
        text = self._transcript.to_plain_text(speaker_names=self._speaker_names)
        QApplication.clipboard().setText(text)
        count = len(self._transcript.segments)
        pos = self.copy_all_btn.mapToGlobal(self.copy_all_btn.rect().bottomLeft())
        QToolTip.showText(pos, f"Copied {count} segments to clipboard", self.copy_all_btn, self.copy_all_btn.rect(), 2000)
