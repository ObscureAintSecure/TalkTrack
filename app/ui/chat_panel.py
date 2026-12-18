"""Chat panel for asking questions about transcripts."""

import json
import logging
from pathlib import Path
from PyQt6.QtCore import Qt, pyqtSignal, QThread
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
    QPushButton, QLabel, QScrollArea,
)

from app.utils.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)


class ChatMessage(QWidget):
    def __init__(self, role, content, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)

        label = QLabel(content)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        if role == "user":
            label.setStyleSheet(
                "background-color: #313244; color: #cdd6f4; "
                "padding: 8px; border-radius: 8px; font-size: 13px;"
            )
        else:
            label.setStyleSheet(
                "background-color: #1e1e2e; color: #cdd6f4; "
                "padding: 8px; border-radius: 8px; font-size: 13px;"
            )

        layout.addWidget(label)


class ChatWorker(QThread):
    response_ready = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, get_provider, context, prompt):
        super().__init__()
        # The provider is created here, in the worker's thread: loading its
        # SDK takes seconds and used to freeze the window (#164).
        self._get_provider = get_provider
        self._context = context
        self._prompt = prompt

    def run(self):
        try:
            provider = self._get_provider()
            if provider is None:
                raise RuntimeError("AI provider not configured.")
            result = provider.complete(self._prompt, self._context)
            self.response_ready.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class ChatPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._history = []
        self._context = ""
        self._get_provider = lambda: None
        self._provider_available = False
        self._worker = None
        self._session_dir = None
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._no_provider_label = QLabel(
            "AI provider not configured. Go to Settings > AI Assistant to set up."
        )
        self._no_provider_label.setStyleSheet("color: #a6adc8; padding: 16px;")
        self._no_provider_label.setWordWrap(True)
        layout.addWidget(self._no_provider_label)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setVisible(False)
        self._messages_container = QWidget()
        self._messages_layout = QVBoxLayout(self._messages_container)
        self._messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._messages_container)
        layout.addWidget(self._scroll, 1)

        input_row = QHBoxLayout()
        self._input = QLineEdit()
        self._input.setPlaceholderText("Ask about this recording...")
        self._input.returnPressed.connect(self._send_message)
        input_row.addWidget(self._input)

        self._send_btn = QPushButton("Send")
        self._send_btn.clicked.connect(self._send_message)
        input_row.addWidget(self._send_btn)

        layout.addLayout(input_row)

    def set_provider_source(self, get_provider, available):
        """get_provider() returns the provider, creating it if needed; it is
        called from the chat worker's thread. available: one is configured."""
        self._get_provider = get_provider
        self._provider_available = available
        self._no_provider_label.setVisible(not available)
        self._scroll.setVisible(available)

    def set_context(self, context):
        self._context = context

    def set_session_dir(self, session_dir):
        self._session_dir = session_dir
        self._load_history()

    def active_worker(self):
        """Return the in-flight ChatWorker, if any (for shutdown handling)."""
        return self._worker

    def clear_chat(self):
        self._history = []
        while self._messages_layout.count():
            item = self._messages_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _send_message(self):
        text = self._input.text().strip()
        if not text or not self._provider_available:
            return

        self._input.clear()
        self._add_message("user", text)

        from app.ai.chat import format_chat_prompt
        prompt = format_chat_prompt(text, self._history[:-1])

        self._send_btn.setEnabled(False)
        self._worker = ChatWorker(self._get_provider, self._context, prompt)
        # The answer belongs to this recording, even if another is shown by
        # the time it arrives (#88).
        self._worker.session_dir = self._session_dir
        self._worker.history = list(self._history)
        self._worker.response_ready.connect(self._on_response)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_response(self, response, worker=None):
        worker = worker or self.sender() or self._worker
        self._send_btn.setEnabled(True)
        if worker.session_dir != self._session_dir:
            self._save_answer_for(worker, response)
            return
        self._add_message("assistant", response)
        self._save_history()

    def _on_error(self, error, worker=None):
        worker = worker or self.sender() or self._worker
        self._send_btn.setEnabled(True)
        if worker.session_dir != self._session_dir:
            return
        self._add_message("assistant", f"Error: {error}")

    @staticmethod
    def _save_answer_for(worker, response):
        """Save an answer to the recording it was asked about, now not shown."""
        if not worker.session_dir:
            return
        path = Path(worker.session_dir) / "chat_history.json"
        history = worker.history + [{"role": "assistant", "content": response}]
        try:
            atomic_write_json(path, history, indent=2)
        except OSError:
            logger.warning("Could not save %s", path, exc_info=True)

    def _add_message(self, role, content):
        self._history.append({"role": role, "content": content})
        widget = ChatMessage(role, content)
        self._messages_layout.addWidget(widget)
        self._scroll.verticalScrollBar().setValue(
            self._scroll.verticalScrollBar().maximum()
        )

    def _save_history(self):
        if not self._session_dir:
            return
        path = Path(self._session_dir) / "chat_history.json"
        try:
            atomic_write_json(path, self._history, indent=2)
        except OSError:
            # Runs in a Qt completion callback: keep the chat on screen.
            logger.warning("Could not save %s", path, exc_info=True)

    def _load_history(self):
        self.clear_chat()
        if not self._session_dir:
            return
        path = Path(self._session_dir) / "chat_history.json"
        if not path.exists():
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                history = json.load(f)
            if not isinstance(history, list):
                return
            for msg in history:
                if (isinstance(msg, dict) and isinstance(msg.get("role"), str)
                        and isinstance(msg.get("content"), str)):
                    self._add_message(msg["role"], msg["content"])
        except (json.JSONDecodeError, OSError):
            pass
