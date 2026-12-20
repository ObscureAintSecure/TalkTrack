"""Suite-wide fixtures."""
import pytest

from app.utils import credentials


class FakeCredentialManager:
    """In-memory stand-in for Windows Credential Manager."""

    def __init__(self):
        self.entries = {}
        self.fail_reads = False
        self.fail_writes = False

    def get(self, name):
        if self.fail_reads:
            raise OSError("credential manager unavailable")
        return self.entries.get(name)

    def set(self, name, value):
        if self.fail_writes:
            raise OSError("credential manager unavailable")
        self.entries[name] = value

    def delete(self, name):
        self.entries.pop(name, None)


@pytest.fixture(autouse=True)
def fake_credential_manager(monkeypatch):
    """No test may read or write the real Credential Manager (#116)."""
    fake = FakeCredentialManager()
    monkeypatch.setattr(credentials, "_backend", fake)
    return fake
