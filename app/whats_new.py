"""Notes shown in the "What's new" dialog after an update (#169).

Users update with ``git pull`` and there are no releases, so the notes are
numbered here and the config remembers the highest number seen. A change
users should hear about gets a new entry, with the next id, in the same
commit. No Qt in this module.

Entry keys:
    id            int, unique, higher is newer
    version       app version it shipped in (app/version.py at the time)
    title, body   what changed, in a sentence or two
    highlight     optional; only the newest highlighted entry shown stands out
    action        optional "settings:<tab>", with action_label for its button
"""

# Tabs an action may open; SettingsDialog.show_tab matches them by title.
SETTINGS_TABS = ("general", "audio", "output", "transcription", "ai assistant")

# How many notes the startup dialog lists before "and N earlier changes".
STARTUP_CAP = 5

ENTRIES = [
    {
        "id": 3,
        "version": "1.1.0",
        "title": "API keys are no longer stored as plain text",
        "body": (
            "Your AI provider keys and HuggingFace token were moved out of "
            "settings.json on their own. Nothing to do. Settings > General "
            "chooses where they are kept: Windows Credential Manager, or "
            "encrypted in the settings file."
        ),
        "highlight": True,
        "action": "settings:general",
        "action_label": "Open Settings",
    },
    {
        "id": 2,
        "version": "1.1.0",
        "title": "Fix the speaker on transcript lines",
        "body": (
            "Right-click a line and pick Assign Speaker to move it to someone "
            "else. Ctrl+click or Shift+click selects several lines to assign "
            "at once."
        ),
    },
    {
        "id": 1,
        "version": "1.1.0",
        "title": "Import audio or video files",
        "body": (
            "File > Import brings in a recording made somewhere else and "
            "transcribes it like one of your own."
        ),
    },
]


def latest_id(entries):
    return max((e["id"] for e in entries), default=0)


def startup_plan(entries, seen, fresh, enabled=True):
    """What to show at startup: ``(entries newest first, seen value to store)``.

    ``seen`` is the stored id, None when there is none yet. A fresh install has
    nothing to compare with and starts caught up; so does a user who turned
    the dialog off, so turning it back on does not replay old notes.
    """
    if not isinstance(seen, int) or isinstance(seen, bool):
        seen = None
    newest = latest_id(entries)
    if seen is None:
        if fresh:
            return [], newest
        seen = 0
    if not enabled:
        return [], max(seen, newest)
    unseen = sorted((e for e in entries if e["id"] > seen),
                    key=lambda e: e["id"], reverse=True)
    return unseen, max(seen, newest)


def split_visible(entries, cap=STARTUP_CAP):
    """``(entries to list, how many more there are)``."""
    if cap is None or len(entries) <= cap:
        return list(entries), 0
    return list(entries[:cap]), len(entries) - cap


def by_version(entries):
    """``[(version, entries)]``, keeping the order, neighbours grouped."""
    groups = []
    for entry in entries:
        version = entry.get("version")
        if groups and groups[-1][0] == version:
            groups[-1][1].append(entry)
        else:
            groups.append((version, [entry]))
    return groups


def highlighted_id(entries):
    """Id of the one entry to make stand out, or None."""
    marked = [e["id"] for e in entries if e.get("highlight")]
    return max(marked) if marked else None
