import copy
import json
import logging
import os
from pathlib import Path

from app.utils import credentials
from app.utils.atomic_io import atomic_write_text


DEFAULT_CONFIG = {
    "audio": {
        "sample_rate": 16000,
        "channels": 1,
        "mic_device": None,
        "loopback_device": None,
        "last_mic": "",
        "last_mic2": "",
        "capture_mode": "legacy",
        "selected_apps": [],
        "hidden_devices": [],
        "mic_count": 1,
        "mic_mute_on_start": False,
        "mic_gain": 1.0,
        "follow_windows_mic_mute": False,
    },
    "output": {
        "directory": str(Path(__file__).parent.parent.parent / "recordings"),
        "format": "wav",
        "filename_template": "recording_{timestamp}",
    },
    "transcription": {
        "model_size": "base",
        "language": None,
        "device": "cpu",
        "min_duration": 10,
        "batch_size": 1,
        # Transcribe while recording (#139); Intel GPU only, opt-in.
        "live": False,
    },
    "diarization": {
        "enabled": True,
        "hf_token": "",
        "min_speakers": None,
        "max_speakers": None,
        # Recognise named speakers across recordings by voice (#128). Off by
        # default: it stores voice embeddings (biometric data) on disk.
        "voice_profiles": False,
    },
    "ai": {
        "provider": "none",
        "api_key": "",
        "model": "",
        "local_model_path": "",
        "embed_model": "all-MiniLM-L6-v2",
        "auto_summarize": True,
        "provider_settings": {},
    },
    "general": {
        "min_recording_length": 5,
        "auto_record": False,
        "auto_record_threshold": 5,
        "auto_transcribe": True,
        "silence_auto_stop": True,
        "silence_duration": 120,
        "meeting_end_prompt": True,
        "minimize_to_tray": False,
        "show_tray_hint": True,
        "start_menu_offer_done": False,
        # Where API keys and the HuggingFace token are kept (#116):
        # "credential_manager" or "settings_file" (encrypted with DPAPI).
        "secret_store": credentials.DEFAULT_STORE,
        # "What's new" dialog (#169): highest note id seen (None = never
        # recorded), and whether it shows on its own after an update.
        "whats_new_seen": None,
        "whats_new_show": True,
    },
    "ui": {
        "theme": "dark",
        "speakers_collapsed": False,
    },
}

CONFIG_DIR = Path.home() / ".talktrack"
CONFIG_FILE = CONFIG_DIR / "settings.json"


class Config:
    def __init__(self):
        self._data = {}
        self._runtime_output_dir = None
        self._vault = credentials.SecretVault()
        self.load()

    def load(self):
        # No settings yet: a new install, not an update (#169).
        self.fresh_install = not CONFIG_FILE.exists()
        self._data = None
        migrate = False
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r") as f:
                    saved = json.load(f)
                if not isinstance(saved, dict):
                    raise ValueError("settings root is not an object")
                self._data = self._deep_merge(DEFAULT_CONFIG, saved)
                migrate = self._vault.unseal(self._data, self._secret_store())
            except (json.JSONDecodeError, ValueError, OSError):
                self._backup_corrupt_file()
        if self._data is None:
            self._data = copy.deepcopy(DEFAULT_CONFIG)
        try:
            os.makedirs(self._data["output"]["directory"], exist_ok=True)
        except OSError:
            logging.getLogger(__name__).warning(
                "Cannot access output directory %s — using default for this session",
                self._data["output"]["directory"],
            )
            self._runtime_output_dir = DEFAULT_CONFIG["output"]["directory"]
            os.makedirs(self._runtime_output_dir, exist_ok=True)
        if migrate:
            # A secret was in plain text or in the other store (#116).
            self.save()
            self._scrub_backup()

    def _secret_store(self):
        general = self._data.get("general")
        return general.get("secret_store") if isinstance(general, dict) else None

    def save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        # Secrets go to their store here; the file never gets them (#116).
        text = json.dumps(self._vault.seal(self._data, self._secret_store()), indent=2)
        try:
            atomic_write_text(CONFIG_FILE, text)
        except PermissionError:
            logging.getLogger(__name__).warning(
                "Atomic save failed (file locked?) — falling back to in-place write"
            )
            try:
                with open(CONFIG_FILE, "w") as f:
                    f.write(text)
            except Exception:
                logging.getLogger(__name__).exception(
                    "In-place save also failed — settings not persisted"
                )

    def _backup_corrupt_file(self):
        try:
            backup = CONFIG_FILE.parent / (CONFIG_FILE.name + ".bak")
            os.replace(CONFIG_FILE, backup)
        except OSError:
            pass

    def _scrub_backup(self):
        """Blank the secrets in the corrupt-file backup, which is plain text."""
        backup = CONFIG_FILE.parent / (CONFIG_FILE.name + ".bak")
        try:
            text = backup.read_text(encoding="utf-8")
            scrubbed = text
            for path in credentials.secret_paths(self._data):
                value = self.get(*path)
                if isinstance(value, str) and value:
                    scrubbed = scrubbed.replace(value, "")
            if scrubbed != text:
                atomic_write_text(backup, scrubbed)
        except (OSError, UnicodeDecodeError):
            pass

    def get(self, *keys):
        if (self._runtime_output_dir is not None
                and len(keys) == 2 and keys == ("output", "directory")):
            return self._runtime_output_dir
        value = self._data
        for key in keys:
            value = value[key]
        return value

    def set(self, *keys_and_value):
        keys = keys_and_value[:-1]
        value = keys_and_value[-1]
        if keys == ("output", "directory"):
            self._runtime_output_dir = None
        d = self._data
        for key in keys[:-1]:
            d = d[key]
        d[keys[-1]] = value
        self.save()

    @property
    def data(self):
        return self._data

    def _deep_merge(self, base, override):
        # Deep-copy so missing sections don't alias (and later mutate)
        # the module-global DEFAULT_CONFIG through Config.set().
        result = copy.deepcopy(base)
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value
        return result
