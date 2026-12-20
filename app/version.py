"""The app version. pyproject.toml and uv.lock carry the same number (#170).

Bump it when a change users will notice ships, and put that version on the
new note in app/whats_new.py. Semantic versioning, MAJOR.MINOR.PATCH:

    PATCH  bug fixes only (1.1.0 -> 1.1.1)
    MINOR  new features, nothing breaks (1.1.1 -> 1.2.0)
    MAJOR  a change that breaks something users rely on: settings or
           recordings an older build cannot read, a removed feature (-> 2.0.0)
"""

__version__ = "1.1.0"
