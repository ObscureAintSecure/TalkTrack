"""Collapsible speaker name editing panel."""
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QCompleter
)
from PyQt6.QtCore import Qt, QStringListModel, pyqtSignal

from app.ui.speaker_name_suggestions import known_speaker_names, matching_names


# Speaker colors — must match the list in transcript_viewer.py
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


def _extract_speakers(segments):
    """Extract unique speaker IDs from segments, sorted."""
    speakers = set()
    for seg in segments:
        if seg.speaker:
            speakers.add(seg.speaker)
    return sorted(speakers)


def speaker_turns(segments, speaker_id):
    """Indices of the segments where a turn by speaker_id starts.

    A turn is a run of consecutive segments by the same speaker, so jumping
    through turns skips the rest of a long monologue.
    """
    turns = []
    previous = None
    for i, seg in enumerate(segments):
        if seg.speaker == speaker_id and previous != speaker_id:
            turns.append(i)
        previous = seg.speaker
    return turns


def next_turn(turns, after_index):
    """The first turn after after_index, wrapping round to the first one.

    Returns (segment index, 1-based position in turns), or None without turns.
    after_index is -1 to start from the beginning.
    """
    if not turns:
        return None
    for position, index in enumerate(turns, start=1):
        if index > after_index:
            return index, position
    return turns[0], 1


def _speaker_summary(segments, speaker_id):
    """Tooltip text for a speaker: turns and talk time."""
    turns = len(speaker_turns(segments, speaker_id))
    seconds = sum(s.end - s.start for s in segments if s.speaker == speaker_id)
    minutes, secs = divmod(int(round(seconds)), 60)
    talk = f"{minutes} min {secs:02d} s" if minutes else f"{secs} s"
    plural = "turn" if turns == 1 else "turns"
    return (f"{turns} {plural}, {talk} of speech.\n"
            "Click to jump to this speaker's next turn in the transcript.")


class SpeakerNamePanel(QWidget):
    """Collapsible panel for mapping speaker IDs to friendly names.

    Emits names_changed whenever any name is edited.
    """

    names_changed = pyqtSignal(dict)  # {speaker_id: name}
    jump_requested = pyqtSignal(str)  # speaker_id whose next turn to show

    def __init__(self, config=None, parent=None):
        super().__init__(parent)
        self._config = config
        self._speaker_ids = []
        self._name_edits = {}  # speaker_id -> QLineEdit
        self._speaker_names = {}  # speaker_id -> name str
        self._known_names = []  # names used in other recordings, most used first
        self._turn_labels = {}  # speaker_id -> QLabel showing "3/12"
        self._collapsed = config.get("ui", "speakers_collapsed") if config else False
        self._setup_ui()
        self.hide()  # hidden until speakers exist

    def _setup_ui(self):
        self._main_layout = QVBoxLayout(self)
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(4)

        # Header row with toggle
        header_row = QHBoxLayout()
        self._toggle_btn = QPushButton("\u25bc Speakers")
        self._toggle_btn.setObjectName("speakerPanelToggle")
        self._toggle_btn.setFlat(True)
        self._toggle_btn.setStyleSheet(
            "text-align: left; font-weight: bold; color: #89b4fa; "
            "font-size: 13px; padding: 4px 0; border: none;"
        )
        self._toggle_btn.clicked.connect(self._toggle_collapsed)
        header_row.addWidget(self._toggle_btn)
        header_row.addStretch()
        self._main_layout.addLayout(header_row)

        # Container for speaker rows (collapsible)
        self._rows_container = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.setContentsMargins(8, 0, 0, 0)
        self._rows_layout.setSpacing(4)
        self._main_layout.addWidget(self._rows_container)

    def set_speakers(self, segments, speaker_names=None):
        """Populate panel from transcript segments and optional existing names.

        Args:
            segments: list of TranscriptSegment
            speaker_names: dict of {speaker_id: name} or None
        """
        self._speaker_ids = _extract_speakers(segments)
        self._speaker_names = dict(speaker_names) if speaker_names else {}

        if not self._speaker_ids:
            self.hide()
            return

        self._known_names = self._load_known_names()

        self.show()
        arrow = "\u25b6" if self._collapsed else "\u25bc"
        self._toggle_btn.setText(f"{arrow} Speakers ({len(self._speaker_ids)} detected)")
        self._rows_container.setVisible(not self._collapsed)

        # Clear existing rows
        self._name_edits.clear()
        self._turn_labels.clear()
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Build rows
        for i, speaker_id in enumerate(self._speaker_ids):
            row_widget = QWidget()
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 2, 0, 2)

            # Color swatch
            color = SPEAKER_COLORS[i % len(SPEAKER_COLORS)]
            swatch = QLabel("\u25cf")
            swatch.setStyleSheet(f"color: {color}; font-size: 16px;")
            swatch.setFixedWidth(20)
            row_layout.addWidget(swatch)

            # Speaker ID: a link to the speaker's turns in the transcript
            id_link = QPushButton(speaker_id)
            id_link.setFlat(True)
            id_link.setCursor(Qt.CursorShape.PointingHandCursor)
            id_link.setStyleSheet(
                "QPushButton { color: #a6adc8; font-size: 12px; border: none; "
                "background: transparent; padding: 0; min-width: 0; text-align: left; }"
                "QPushButton:hover { color: #89b4fa; text-decoration: underline; }"
            )
            id_link.setFixedWidth(100)
            id_link.setToolTip(_speaker_summary(segments, speaker_id))
            id_link.clicked.connect(
                lambda _checked=False, sid=speaker_id: self.jump_requested.emit(sid)
            )
            row_layout.addWidget(id_link)

            # "3/12" once the user has jumped to one of this speaker's turns
            turn_label = QLabel()
            turn_label.setStyleSheet("color: #585b70; font-size: 11px;")
            turn_label.setFixedWidth(40)
            row_layout.addWidget(turn_label)
            self._turn_labels[speaker_id] = turn_label

            # Arrow
            arrow = QLabel("\u2192")
            arrow.setStyleSheet("color: #585b70;")
            arrow.setFixedWidth(20)
            row_layout.addWidget(arrow)

            # Name edit
            name_edit = QLineEdit()
            name_edit.setPlaceholderText("Enter name...")
            name_edit.setMaximumHeight(28)
            existing_name = self._speaker_names.get(speaker_id, "")
            if existing_name:
                name_edit.setText(existing_name)
            name_edit.textChanged.connect(self._on_name_changed)
            self._attach_suggestions(speaker_id, name_edit)
            row_layout.addWidget(name_edit)

            self._name_edits[speaker_id] = name_edit
            self._rows_layout.addWidget(row_widget)

    def get_speaker_names(self):
        """Return current speaker name mappings (only non-empty names)."""
        names = {}
        for speaker_id, edit in self._name_edits.items():
            name = edit.text().strip()
            if name:
                names[speaker_id] = name
        return names

    def focus_speaker(self, speaker_id):
        """Focus the name edit for the given speaker ID."""
        if speaker_id in self._name_edits:
            if self._collapsed:
                self._toggle_collapsed()
            self._name_edits[speaker_id].setFocus()
            self._name_edits[speaker_id].selectAll()

    def set_turn_position(self, speaker_id, position, total):
        """Show which of the speaker's turns is on screen ("3/12"); clear the others."""
        for sid, label in self._turn_labels.items():
            label.setText(f"{position}/{total}" if sid == speaker_id else "")

    def _on_name_changed(self, text):
        """Emit names_changed whenever any name field changes."""
        self.names_changed.emit(self.get_speaker_names())

    # --- Name suggestions ---

    def _load_known_names(self):
        """Names used in the other recordings, so one person keeps one spelling."""
        if not self._config:
            return []
        try:
            return known_speaker_names(self._config.get("output", "directory"))
        except Exception:
            return []  # suggestions are a convenience; never block naming

    def _attach_suggestions(self, speaker_id, name_edit):
        """Pop up matching known names while the user types in name_edit.

        The completer is filled by matching_names, not by Qt's own prefix
        filter, so a name matches by any word, ignoring case and accents.
        """
        model = QStringListModel(name_edit)
        completer = QCompleter(model, name_edit)
        completer.setWidget(name_edit)
        completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setMaxVisibleItems(8)
        completer.activated[str].connect(name_edit.setText)
        name_edit.textEdited.connect(
            lambda text: self._show_suggestions(speaker_id, text, model, completer)
        )

    def _show_suggestions(self, speaker_id, text, model, completer):
        used_elsewhere = [
            name for sid, name in self.get_speaker_names().items() if sid != speaker_id
        ]
        names = matching_names(self._known_names, text, exclude=used_elsewhere)
        model.setStringList(names)
        if names:
            completer.complete()
        else:
            completer.popup().hide()

    def _toggle_collapsed(self):
        self._collapsed = not self._collapsed
        self._rows_container.setVisible(not self._collapsed)
        arrow = "\u25b6" if self._collapsed else "\u25bc"
        count = len(self._speaker_ids)
        self._toggle_btn.setText(f"{arrow} Speakers ({count} detected)")
        if self._config:
            self._config.set("ui", "speakers_collapsed", self._collapsed)
