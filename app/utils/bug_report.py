"""Diagnostics used by the Help menu and the crash dialog."""

from pathlib import Path
import platform
import sys


def get_log_file():
    """Return the path to the log file."""
    return Path.home() / ".talktrack" / "talktrack.log"


def get_log_tail(lines=30):
    """Return the last N lines of the log file."""
    try:
        text = get_log_file().read_text(encoding="utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])
    except OSError:
        return "(could not read log file)"


def build_bug_report_url(error_text=""):
    """Build a GitHub issue URL pre-filled with system info and error details."""
    import urllib.parse

    body_parts = [
        "## Description",
        "(Describe what you were doing when the problem occurred)",
        "",
        "## System Info",
        f"- **OS:** {platform.platform()}",
        f"- **Python:** {sys.version.split()[0]}",
    ]

    try:
        import torch
        body_parts.append(f"- **PyTorch:** {torch.__version__}")
        body_parts.append(f"- **CUDA available:** {torch.cuda.is_available()}")
    except ImportError:
        body_parts.append("- **PyTorch:** not installed")

    if error_text:
        body_parts.extend([
            "",
            "## Error",
            "```",
            error_text[-1500:],  # Trim to avoid URL length limits
            "```",
        ])

    body_parts.extend([
        "",
        "## Recent Log",
        "```",
        get_log_tail(15),
        "```",
    ])

    body = "\n".join(body_parts)
    params = urllib.parse.urlencode({
        "title": "[Bug] ",
        "body": body,
        "labels": "bug",
    })
    return f"https://github.com/ObscureAintSecure/TalkTrack/issues/new?{params}"
