"""Exercise process-wide startup in a fresh interpreter, away from user data."""

import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent
from urllib.parse import parse_qs, urlsplit

import pytest


def _run(tmp_path, code):
    # -S keeps Qt and Torch out of the test even if installed in this environment.
    subprocess.run(
        [sys.executable, "-B", "-S", "-c", dedent(code)],
        env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)},
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=30,
    )


@pytest.mark.parametrize("module", ["main", "app.utils.bug_report"])
def test_import_leaves_process_and_home_alone(tmp_path, module):
    _run(tmp_path, f"""
        import logging
        import os
        import sys
        import warnings

        class NoStartupImports:
            def find_spec(self, fullname, path, target=None):
                if fullname in ("torch", "PyQt6"):
                    raise AssertionError(fullname)

        sys.meta_path.insert(0, NoStartupImports())
        root = logging.getLogger()
        handlers, level = root.handlers[:], root.level
        stderr, hook = sys.stderr, sys.excepthook
        filters, env = warnings.filters[:], os.environ.copy()

        __import__({module!r})

        assert sys.stderr is stderr and sys.excepthook is hook
        assert root.handlers == handlers and root.level == level
        assert warnings.filters == filters and os.environ == env
    """)
    assert not list(tmp_path.iterdir())


def test_bootstrap_configures_logging_and_windows_workarounds(tmp_path):
    _run(tmp_path, r"""
        import ctypes
        import os
        import sys
        import warnings
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock
        import main

        set_id = Mock()
        ctypes.windll = SimpleNamespace(shell32=SimpleNamespace(
            SetCurrentProcessExplicitAppUserModelID=set_id,
        ))
        ctypes.HRESULT = ctypes.c_long
        torch = Path.home() / "torch"
        (torch / "lib").mkdir(parents=True)
        sys.modules["torch"] = SimpleNamespace(__file__=str(torch / "__init__.py"))
        os.add_dll_directory = Mock()

        sys.stderr = None  # pythonw
        main._bootstrap()

        set_id.assert_called_once_with("TalkTrack.TalkTrack.1")
        os.add_dll_directory.assert_called_once_with(str(torch / "lib"))
        assert "PyQt6" not in sys.modules
        with warnings.catch_warnings(record=True) as caught:
            warnings.warn("std(): degrees of freedom")
            warnings.warn_explicit("codec", UserWarning, "io.py", 1, module="pyannote.audio.core.io")
            assert not caught
        sys.stderr.write("startup test message")
    """)
    log = (tmp_path / ".talktrack" / "talktrack.log").read_text(encoding="utf-8")
    assert "TalkTrack starting" in log
    assert "startup test message" in log


def test_bug_report_uses_the_recent_log_and_trims_errors(tmp_path, monkeypatch):
    from app.utils import bug_report

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setitem(sys.modules, "torch", None)
    assert bug_report.get_log_tail() == "(could not read log file)"
    path = bug_report.get_log_file()
    path.parent.mkdir()
    path.write_text("\n".join(f"line {i}" for i in range(16)), encoding="utf-8")

    url = urlsplit(bug_report.build_bug_report_url("old" + "x" * 1497 + "&?#"))
    query = parse_qs(url.query)
    assert url.path.endswith("/issues/new")
    assert query["labels"] == ["bug"]
    body = query["body"][0]
    assert "old" + "x" * 1497 not in body
    assert "x" * 1497 + "&?#" in body
    assert "line 0\n" not in body
    assert "line 1\n" in body and "line 15\n" in body
