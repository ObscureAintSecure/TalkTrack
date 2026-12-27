import sys
import os
import logging
import logging.handlers
import platform
import traceback
import warnings
import ctypes
from pathlib import Path

from app.utils.bug_report import build_bug_report_url, get_log_file
from app.utils.bug_report import get_log_tail as get_log_tail


# Redirect stderr to log file so uncaught tracebacks are captured
class _StderrToLog:
    def __init__(self, logger):
        self._logger = logger
        self._buf = ""

    def write(self, msg):
        if msg and msg.strip():
            self._logger.error(msg.rstrip())

    def flush(self):
        pass


def _configure_logging():
    log_file = get_log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [
        logging.handlers.RotatingFileHandler(
            log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        ),
    ]
    # Under a real console (start_debug.bat runs `python`, not `pythonw`) also
    # log to it — the stderr redirect below would otherwise leave it blank.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )
    logger = logging.getLogger("talktrack")
    logger.info("TalkTrack starting — Python %s on %s", sys.version, platform.platform())
    sys.stderr = _StderrToLog(logger)
    return logger


def _bootstrap():
    """Perform process-wide setup before importing Qt or creating QApplication."""
    # Set Windows AppUserModelID so the taskbar shows our icon, not Python's.
    # Must be called before QApplication is created. Uses explicit arg/res types
    # to ensure the wide string is passed correctly.
    try:
        _SetAppID = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        _SetAppID.argtypes = [ctypes.c_wchar_p]
        _SetAppID.restype = ctypes.HRESULT
        _SetAppID("TalkTrack.TalkTrack.1")
    except Exception:
        pass

    logger = _configure_logging()

    # Suppress noisy torchcodec warnings (we use soundfile for audio loading).
    warnings.filterwarnings("ignore", module=r"pyannote\.audio\.core\.io")
    warnings.filterwarnings("ignore", message=".*std\\(\\).*degrees of freedom.*")

    # Fix DLL search path for PyTorch before QApplication init.
    try:
        import torch
        torch_lib = os.path.join(os.path.dirname(torch.__file__), "lib")
        if hasattr(os, "add_dll_directory") and os.path.isdir(torch_lib):
            os.add_dll_directory(torch_lib)
    except ImportError:
        pass
    return logger


def _exception_handler(exc_type, exc_value, exc_tb):
    """Global exception handler — log the error and show a crash dialog."""
    if exc_type == KeyboardInterrupt:
        sys.exit(0)

    error_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    logging.getLogger("talktrack").critical("Uncaught exception:\n%s", error_text)

    try:
        import webbrowser
        from PyQt6.QtWidgets import QMessageBox

        msg = QMessageBox()
        msg.setWindowTitle("TalkTrack — Unexpected Error")
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setText("TalkTrack encountered an unexpected error.")
        msg.setInformativeText(str(exc_value))
        msg.setDetailedText(error_text)

        report_btn = msg.addButton("Report Bug", QMessageBox.ButtonRole.ActionRole)
        open_log_btn = msg.addButton("Open Log", QMessageBox.ButtonRole.HelpRole)
        msg.addButton(QMessageBox.StandardButton.Close)

        msg.exec()

        clicked = msg.clickedButton()
        if clicked == report_btn:
            webbrowser.open(build_bug_report_url(error_text))
        elif clicked == open_log_btn:
            os.startfile(str(get_log_file()))
    except Exception:
        pass


def load_stylesheet():
    style_path = Path(__file__).parent / "resources" / "style.qss"
    if style_path.exists():
        return style_path.read_text()
    return ""


def main():
    logger = _bootstrap()

    from PyQt6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setApplicationName("TalkTrack")
    app.setOrganizationName("TalkTrack")

    # Set app icon
    from PyQt6.QtGui import QIcon
    icon_path = Path(__file__).parent / "resources" / "talktrack.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    # Install global exception handler
    sys.excepthook = _exception_handler

    # Apply dark theme stylesheet
    stylesheet = load_stylesheet()
    if stylesheet:
        app.setStyleSheet(stylesheet)

    # Show splash screen while heavy modules load
    from PyQt6.QtWidgets import QSplashScreen
    from PyQt6.QtGui import QPixmap, QPainter, QColor, QFont
    from PyQt6.QtCore import Qt

    splash_pixmap = QPixmap(340, 120)
    splash_pixmap.fill(QColor("#1e1e2e"))
    painter = QPainter(splash_pixmap)
    painter.setPen(QColor("#89b4fa"))
    painter.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
    painter.drawText(splash_pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "TalkTrack")
    painter.setPen(QColor("#a6adc8"))
    painter.setFont(QFont("Segoe UI", 10))
    r = splash_pixmap.rect()
    r.setTop(r.center().y() + 10)
    painter.drawText(r, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "Loading...")
    painter.end()

    splash = QSplashScreen(splash_pixmap)
    splash.show()
    app.processEvents()

    from app.main_window import MainWindow
    window = MainWindow()
    if icon_path.exists():
        window.setWindowIcon(QIcon(str(icon_path)))
    window.show()
    splash.finish(window)

    # Force taskbar icon via Win32 API (needed for Microsoft Store Python)
    if icon_path.exists():
        try:
            WM_SETICON = 0x0080
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            hwnd = int(window.winId())
            hicon_big = ctypes.windll.user32.LoadImageW(
                None, str(icon_path), IMAGE_ICON, 48, 48,
                LR_LOADFROMFILE,
            )
            hicon_small = ctypes.windll.user32.LoadImageW(
                None, str(icon_path), IMAGE_ICON, 16, 16,
                LR_LOADFROMFILE,
            )
            if hicon_big:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 1, hicon_big)
            if hicon_small:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 0, hicon_small)
        except Exception:
            pass

    # Set AppUserModelID on the window itself (not just the process).
    # MS Store Python's AppX manifest can override the process-level ID,
    # but per-window IDs via SHGetPropertyStoreForWindow take precedence.
    try:
        from comtypes import GUID
        hwnd = int(window.winId())
        IID_IPropertyStore = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")

        SHGetPropertyStoreForWindow = ctypes.windll.shell32.SHGetPropertyStoreForWindow
        SHGetPropertyStoreForWindow.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)
        ]
        SHGetPropertyStoreForWindow.restype = ctypes.HRESULT

        ppv = ctypes.c_void_p()
        hr = SHGetPropertyStoreForWindow(hwnd, ctypes.byref(IID_IPropertyStore), ctypes.byref(ppv))
        if hr == 0 and ppv.value:
            from app.utils.start_menu import _property_store_set_string
            _property_store_set_string(ppv.value, "TalkTrack.TalkTrack.1")
            logger.info("Set per-window AppUserModelID")
    except Exception as e:
        logger.debug("Could not set per-window AppUserModelID: %s", e)

    logger.info("TalkTrack UI ready")
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
