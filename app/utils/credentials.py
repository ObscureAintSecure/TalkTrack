"""Where API keys and the HuggingFace token are kept (#116).

Config holds the secrets in memory as plain strings, so nothing that reads
them changes. On the way to settings.json they are either moved to Windows
Credential Manager, leaving a placeholder behind, or encrypted in place with
DPAPI for the current Windows account. ``general.secret_store`` chooses.

No Qt. pywin32 is imported inside functions so a broken install costs the
protection, not the app.
"""
import base64
import copy
import logging

logger = logging.getLogger(__name__)

SERVICE = "TalkTrack"
CREDENTIAL_MANAGER = "credential_manager"
SETTINGS_FILE = "settings_file"
DEFAULT_STORE = CREDENTIAL_MANAGER

# What settings.json holds in place of a secret.
PLACEHOLDER = "@credential-manager"
DPAPI_PREFIX = "dpapi:"

_ERROR_NOT_FOUND = 1168


class CredentialManager:
    """Generic credentials named ``TalkTrack/<entry>``."""

    @staticmethod
    def _target(name):
        return f"{SERVICE}/{name}"

    def get(self, name):
        """The stored value, or None when there is no such entry."""
        import pywintypes
        import win32cred
        try:
            cred = win32cred.CredRead(self._target(name), win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error as exc:
            if exc.winerror == _ERROR_NOT_FOUND:
                return None
            raise
        return cred["CredentialBlob"].decode("utf-16-le")

    def set(self, name, value):
        import win32cred
        win32cred.CredWrite({
            "Type": win32cred.CRED_TYPE_GENERIC,
            "TargetName": self._target(name),
            "UserName": name,
            "CredentialBlob": value,
            "Comment": "Stored by TalkTrack",
            "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
        }, 0)

    def delete(self, name):
        import pywintypes
        import win32cred
        try:
            win32cred.CredDelete(self._target(name), win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error as exc:
            if exc.winerror != _ERROR_NOT_FOUND:
                raise


_backend = CredentialManager()


def protect(text):
    """Encrypt for the current Windows account on this machine (DPAPI)."""
    import win32crypt
    blob = win32crypt.CryptProtectData(text.encode("utf-8"), SERVICE, None, None, None, 0)
    return DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")


def unprotect(value):
    import win32crypt
    blob = base64.b64decode(value[len(DPAPI_PREFIX):])
    _, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
    return data.decode("utf-8")


def normalize_store(store):
    return store if store in (CREDENTIAL_MANAGER, SETTINGS_FILE) else DEFAULT_STORE


def secret_paths(data):
    """Key paths of every secret in a settings dict."""
    paths = []
    diarization = data.get("diarization")
    if isinstance(diarization, dict) and "hf_token" in diarization:
        paths.append(("diarization", "hf_token"))
    ai = data.get("ai")
    if isinstance(ai, dict):
        if "api_key" in ai:
            paths.append(("ai", "api_key"))
        providers = ai.get("provider_settings")
        if isinstance(providers, dict):
            for name, settings in providers.items():
                if isinstance(settings, dict) and "api_key" in settings:
                    paths.append(("ai", "provider_settings", name, "api_key"))
    return paths


def entry_name(path):
    """Credential Manager entry for a secret's key path."""
    if path == ("diarization", "hf_token"):
        return "hf_token"
    if path == ("ai", "api_key"):
        return "ai:active"
    return f"ai:{path[2]}"


def _get(data, path):
    for key in path:
        data = data[key]
    return data


def _set(data, path, value):
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


class SecretVault:
    """Moves a settings dict's secrets between memory and their store."""

    def __init__(self):
        # entry name -> value known to be in Credential Manager
        self._in_manager = {}
        # path -> what the file held, for secrets that could not be read.
        # Written back as it was, so a failed read never wipes a secret.
        self._unreadable = {}

    def unseal(self, data, store):
        """Replace placeholders and blobs in ``data`` with the real values.

        Returns True when a secret is not where ``store`` says it belongs
        (plain text, or the other store), so the caller should save.
        """
        store = normalize_store(store)
        self._unreadable = {}
        migrate = False
        for path in secret_paths(data):
            raw = _get(data, path)
            if not isinstance(raw, str) or not raw:
                continue
            name = entry_name(path)
            value = None
            if raw == PLACEHOLDER:
                found_in = CREDENTIAL_MANAGER
                try:
                    value = _backend.get(name)
                except Exception:
                    logger.exception("Could not read %s from Credential Manager", name)
                    self._unreadable[path] = raw
                else:
                    if value:
                        self._in_manager[name] = value
                    else:
                        logger.warning("%s is missing from Credential Manager", name)
            elif raw.startswith(DPAPI_PREFIX):
                found_in = SETTINGS_FILE
                try:
                    value = unprotect(raw)
                except Exception:
                    logger.exception(
                        "Could not decrypt %s (settings from another account or PC?)",
                        name)
                    self._unreadable[path] = raw
            else:
                found_in = None
                value = raw
            _set(data, path, value or "")
            if value and found_in != store:
                migrate = True
        return migrate

    def seal(self, data, store):
        """A copy of ``data`` that is safe to write to settings.json."""
        store = normalize_store(store)
        sealed = copy.deepcopy(data)
        in_use = set()
        for path in secret_paths(sealed):
            value = _get(sealed, path)
            name = entry_name(path)
            if not isinstance(value, str) or not value:
                raw = self._unreadable.get(path)
                if raw is not None:
                    _set(sealed, path, raw)
                    if raw == PLACEHOLDER:
                        in_use.add(name)
                continue
            self._unreadable.pop(path, None)
            if store == CREDENTIAL_MANAGER and self._to_manager(name, value):
                in_use.add(name)
                _set(sealed, path, PLACEHOLDER)
            else:
                _set(sealed, path, self._encrypted(name, value))
        for name in set(self._in_manager) - in_use:
            self._remove_from_manager(name)
        return sealed

    def _to_manager(self, name, value):
        if self._in_manager.get(name) == value:
            return True
        try:
            _backend.set(name, value)
            if _backend.get(name) != value:
                raise OSError("value did not read back")
        except Exception:
            logger.exception(
                "Could not store %s in Credential Manager; keeping it encrypted "
                "in settings.json", name)
            return False
        self._in_manager[name] = value
        return True

    def _encrypted(self, name, value):
        try:
            return protect(value)
        except Exception:
            logger.exception(
                "Could not encrypt %s; it stays in settings.json as plain text", name)
            return value

    def _remove_from_manager(self, name):
        try:
            _backend.delete(name)
        except Exception:
            logger.exception("Could not remove %s from Credential Manager", name)
            return
        self._in_manager.pop(name, None)
