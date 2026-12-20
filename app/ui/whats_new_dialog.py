"""What's new dialog: notes about changes since the last start (#169)."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from app.version import __version__
from app.whats_new import STARTUP_CAP, by_version, highlighted_id, split_visible


class WhatsNewDialog(QDialog):
    """Lists ``entries`` (newest first).

    After ``exec()``: ``action`` is the action of the button the user clicked
    (None when they just closed it), and ``show_after_updates()`` is the state
    of the checkbox.
    """

    def __init__(self, entries, show_after_updates=True, startup=True, parent=None):
        super().__init__(parent)
        self.action = None
        self._entries = list(entries)
        self._cap = STARTUP_CAP if startup else None
        self.setWindowTitle("What's New in TalkTrack")
        self.setMinimumWidth(520)
        self.setMaximumHeight(640)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        heading = QLabel(f"What's new in TalkTrack {__version__}")
        heading.setStyleSheet("font-size: 18px; font-weight: bold; color: #cdd6f4;")
        layout.addWidget(heading)

        count = len(self._entries)
        if startup:
            text = (f"{count} update{'s' if count != 1 else ''} "
                    "since you last opened TalkTrack")
        else:
            text = "Recent changes, newest first"
        subheading = QLabel(text)
        subheading.setStyleSheet("font-size: 12px; color: #a6adc8;")
        layout.addWidget(subheading)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self._scroll, 1)
        self._fill()

        footer = QHBoxLayout()
        self._show_cb = QCheckBox("Show this after updates")
        self._show_cb.setChecked(bool(show_after_updates))
        self._show_cb.setToolTip("Help > What's New shows this list at any time.")
        footer.addWidget(self._show_cb)
        footer.addStretch()
        close_btn = QPushButton("Got it")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

    def show_after_updates(self):
        return self._show_cb.isChecked()

    def _fill(self):
        shown, earlier = split_visible(self._entries, self._cap)
        standout = highlighted_id(shown)
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 6, 0)
        column.setSpacing(8)
        for version, group in by_version(shown):
            if version:
                label = QLabel(f"Version {version}")
                label.setStyleSheet(
                    "font-size: 11px; font-weight: bold; color: #a6adc8;"
                    " padding: 4px 2px 0 2px;")
                column.addWidget(label)
            for entry in group:
                column.addWidget(self._entry_frame(entry, entry["id"] == standout))
        if earlier:
            more = QPushButton(
                f"and {earlier} earlier change{'s' if earlier != 1 else ''}")
            more.setFlat(True)
            more.setCursor(Qt.CursorShape.PointingHandCursor)
            more.setStyleSheet(
                "QPushButton { color: #89b4fa; background: transparent; border: none;"
                " text-align: left;"
                " padding: 4px 12px; }"
                "QPushButton:hover { text-decoration: underline; }")
            more.clicked.connect(self._show_all)
            column.addWidget(more)
        column.addStretch()
        self._scroll.setWidget(body)

    def _show_all(self):
        self._cap = None
        self._fill()

    def _entry_frame(self, entry, standout):
        frame = QFrame()
        frame.setObjectName("whatsNewEntry")
        if standout:
            frame.setStyleSheet(
                "QFrame#whatsNewEntry { background-color: #262b3d;"
                " border: 1px solid #89b4fa; border-radius: 6px; }")
        else:
            frame.setStyleSheet(
                "QFrame#whatsNewEntry { background-color: #181825;"
                " border: 1px solid #313244; border-radius: 6px; }")
        box = QVBoxLayout(frame)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(4)

        title = QLabel(entry["title"])
        title.setWordWrap(True)
        title.setStyleSheet(
            "font-size: 14px; font-weight: bold; color: #cdd6f4;"
            " background: transparent;")
        box.addWidget(title)

        text = QLabel(entry["body"])
        text.setWordWrap(True)
        text.setStyleSheet("font-size: 12px; color: #bac2de; background: transparent;")
        box.addWidget(text)

        action = entry.get("action")
        if action:
            button = QPushButton(entry.get("action_label") or "Open")
            button.clicked.connect(lambda _=False, a=action: self._run_action(a))
            row = QHBoxLayout()
            row.setContentsMargins(0, 6, 0, 0)
            row.addWidget(button)
            row.addStretch()
            box.addLayout(row)
        return frame

    def _run_action(self, action):
        self.action = action
        self.accept()
