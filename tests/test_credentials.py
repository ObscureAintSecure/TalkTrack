"""API keys and tokens kept out of settings.json in plain text (#116)."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from app.utils import config as config_module
from app.utils import credentials
from app.utils.config import Config
from app.utils.credentials import (
    CREDENTIAL_MANAGER, DPAPI_PREFIX, PLACEHOLDER, SETTINGS_FILE, SecretVault,
)

HF = ("diarization", "hf_token")
ACTIVE = ("ai", "api_key")
CLAUDE = ("ai", "provider_settings", "claude", "api_key")


def _data(hf="", active="", claude=None, store=CREDENTIAL_MANAGER):
    data = {
        "general": {"secret_store": store},
        "diarization": {"hf_token": hf, "enabled": True},
        "ai": {"provider": "claude", "api_key": active, "provider_settings": {}},
    }
    if claude is not None:
        data["ai"]["provider_settings"]["claude"] = {"api_key": claude, "model": "m"}
    return data


def _at(data, path):
    for key in path:
        data = data[key]
    return data


class TestSecretPaths(unittest.TestCase):
    def test_lists_every_secret(self):
        paths = credentials.secret_paths(_data(claude="k"))
        self.assertEqual(set(paths), {HF, ACTIVE, CLAUDE})

    def test_tolerates_missing_and_malformed_sections(self):
        self.assertEqual(credentials.secret_paths({}), [])
        self.assertEqual(
            credentials.secret_paths({"ai": {"provider_settings": {"x": "oops"}}}), [])

    def test_entry_names(self):
        self.assertEqual(credentials.entry_name(HF), "hf_token")
        self.assertEqual(credentials.entry_name(ACTIVE), "ai:active")
        self.assertEqual(credentials.entry_name(CLAUDE), "ai:claude")


class TestDpapi(unittest.TestCase):
    def test_round_trip_and_not_readable_in_the_blob(self):
        blob = credentials.protect("sk-secret-value")
        self.assertTrue(blob.startswith(DPAPI_PREFIX))
        self.assertNotIn("sk-secret-value", blob)
        self.assertEqual(credentials.unprotect(blob), "sk-secret-value")


@pytest.fixture(autouse=True)
def _manager(request, fake_credential_manager):
    if request.instance is not None:
        request.instance.manager = fake_credential_manager


class TestSealToCredentialManager(unittest.TestCase):
    def test_secrets_leave_the_file(self):
        data = _data(hf="hf_abc", active="sk-1", claude="sk-1")
        sealed = SecretVault().seal(data, CREDENTIAL_MANAGER)
        for path in (HF, ACTIVE, CLAUDE):
            self.assertEqual(_at(sealed, path), PLACEHOLDER)
        self.assertEqual(self.manager.entries, {
            "hf_token": "hf_abc", "ai:active": "sk-1", "ai:claude": "sk-1"})
        self.assertNotIn("sk-1", json.dumps(sealed))

    def test_does_not_touch_the_data_in_memory(self):
        data = _data(hf="hf_abc")
        before = copy.deepcopy(data)
        SecretVault().seal(data, CREDENTIAL_MANAGER)
        self.assertEqual(data, before)

    def test_empty_secret_stays_empty(self):
        sealed = SecretVault().seal(_data(), CREDENTIAL_MANAGER)
        self.assertEqual(_at(sealed, HF), "")
        self.assertEqual(self.manager.entries, {})

    def test_unchanged_secret_is_not_written_again(self):
        vault = SecretVault()
        data = _data(hf="hf_abc")
        vault.seal(data, CREDENTIAL_MANAGER)
        with patch.object(self.manager, "set") as write:
            vault.seal(data, CREDENTIAL_MANAGER)
        write.assert_not_called()

    def test_cleared_secret_is_removed_from_the_manager(self):
        vault = SecretVault()
        vault.seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        sealed = vault.seal(_data(hf=""), CREDENTIAL_MANAGER)
        self.assertEqual(_at(sealed, HF), "")
        self.assertNotIn("hf_token", self.manager.entries)

    def test_write_failure_falls_back_to_the_encrypted_file(self):
        self.manager.fail_writes = True
        sealed = SecretVault().seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        self.assertTrue(_at(sealed, HF).startswith(DPAPI_PREFIX))
        self.assertEqual(credentials.unprotect(_at(sealed, HF)), "hf_abc")

    def test_a_write_that_does_not_read_back_is_a_failure(self):
        with patch.object(self.manager, "set"):
            sealed = SecretVault().seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        self.assertTrue(_at(sealed, HF).startswith(DPAPI_PREFIX))

    def test_nothing_protects_it_then_plain_text_is_kept(self):
        self.manager.fail_writes = True
        with patch.object(credentials, "protect", side_effect=OSError("no dpapi")):
            sealed = SecretVault().seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        self.assertEqual(_at(sealed, HF), "hf_abc")


class TestSealToSettingsFile(unittest.TestCase):
    def test_secrets_are_encrypted_in_place(self):
        sealed = SecretVault().seal(_data(hf="hf_abc", store=SETTINGS_FILE), SETTINGS_FILE)
        self.assertTrue(_at(sealed, HF).startswith(DPAPI_PREFIX))
        self.assertNotIn("hf_abc", json.dumps(sealed))
        self.assertEqual(self.manager.entries, {})

    def test_unknown_store_means_credential_manager(self):
        sealed = SecretVault().seal(_data(hf="hf_abc"), "nonsense")
        self.assertEqual(_at(sealed, HF), PLACEHOLDER)


class TestUnseal(unittest.TestCase):
    def test_round_trip_through_each_store(self):
        for store in (CREDENTIAL_MANAGER, SETTINGS_FILE):
            with self.subTest(store=store):
                sealed = SecretVault().seal(
                    _data(hf="hf_abc", active="sk-1", claude="sk-1"), store)
                migrate = SecretVault().unseal(sealed, store)
                self.assertFalse(migrate)
                self.assertEqual(_at(sealed, HF), "hf_abc")
                self.assertEqual(_at(sealed, CLAUDE), "sk-1")

    def test_plain_text_is_read_and_asks_for_migration(self):
        data = _data(hf="hf_abc")
        self.assertTrue(SecretVault().unseal(data, CREDENTIAL_MANAGER))
        self.assertEqual(_at(data, HF), "hf_abc")

    def test_secret_in_the_other_store_asks_for_migration(self):
        sealed = SecretVault().seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        self.assertTrue(SecretVault().unseal(sealed, SETTINGS_FILE))
        sealed = SecretVault().seal(_data(hf="hf_abc"), SETTINGS_FILE)
        self.assertTrue(SecretVault().unseal(sealed, CREDENTIAL_MANAGER))

    def test_no_secrets_no_migration(self):
        self.assertFalse(SecretVault().unseal(_data(), CREDENTIAL_MANAGER))

    def test_entry_missing_from_the_manager_reads_as_empty(self):
        data = _data(hf=PLACEHOLDER)
        self.assertFalse(SecretVault().unseal(data, CREDENTIAL_MANAGER))
        self.assertEqual(_at(data, HF), "")


class TestUnreadableSecretsSurvive(unittest.TestCase):
    """A secret that cannot be read now must not be wiped by the next save."""

    def test_manager_read_failure_keeps_the_entry(self):
        vault = SecretVault()
        sealed = vault.seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        self.manager.fail_reads = True
        later = SecretVault()
        later.unseal(sealed, CREDENTIAL_MANAGER)
        self.assertEqual(_at(sealed, HF), "")
        self.manager.fail_reads = False
        again = later.seal(sealed, CREDENTIAL_MANAGER)
        self.assertEqual(_at(again, HF), PLACEHOLDER)
        self.assertEqual(self.manager.entries["hf_token"], "hf_abc")

    def test_blob_that_does_not_decrypt_is_written_back_as_is(self):
        data = _data(hf=DPAPI_PREFIX + "bm90IGEgYmxvYg==", store=SETTINGS_FILE)
        vault = SecretVault()
        vault.unseal(data, SETTINGS_FILE)
        self.assertEqual(_at(data, HF), "")
        again = vault.seal(data, SETTINGS_FILE)
        self.assertEqual(_at(again, HF), DPAPI_PREFIX + "bm90IGEgYmxvYg==")

    def test_typing_a_new_value_replaces_the_unreadable_one(self):
        data = _data(hf=DPAPI_PREFIX + "bm90IGEgYmxvYg==", store=SETTINGS_FILE)
        vault = SecretVault()
        vault.unseal(data, SETTINGS_FILE)
        data["diarization"]["hf_token"] = "hf_new"
        again = vault.seal(data, SETTINGS_FILE)
        self.assertEqual(credentials.unprotect(_at(again, HF)), "hf_new")


class TestSwitchingStores(unittest.TestCase):
    def test_manager_to_file_removes_the_manager_entries(self):
        vault = SecretVault()
        sealed = vault.seal(_data(hf="hf_abc"), CREDENTIAL_MANAGER)
        vault.unseal(sealed, CREDENTIAL_MANAGER)
        moved = vault.seal(sealed, SETTINGS_FILE)
        self.assertTrue(_at(moved, HF).startswith(DPAPI_PREFIX))
        self.assertEqual(self.manager.entries, {})

    def test_removed_provider_is_removed_from_the_manager(self):
        vault = SecretVault()
        vault.seal(_data(claude="sk-1"), CREDENTIAL_MANAGER)
        vault.seal(_data(), CREDENTIAL_MANAGER)
        self.assertNotIn("ai:claude", self.manager.entries)


class ConfigCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.file = tmp / "settings.json"
        self._patchers = [
            patch.object(config_module, "CONFIG_DIR", tmp),
            patch.object(config_module, "CONFIG_FILE", self.file),
        ]
        for p in self._patchers:
            p.start()
        self.out = str(tmp / "recordings")

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self._tmp.cleanup()

    def _write(self, data):
        data.setdefault("output", {})["directory"] = self.out
        self.file.write_text(json.dumps(data), encoding="utf-8")

    def _on_disk(self):
        return json.loads(self.file.read_text(encoding="utf-8"))


class TestConfigKeepsSecretsOutOfTheFile(ConfigCase):
    def test_default_store_is_the_credential_manager(self):
        self.assertEqual(Config().get("general", "secret_store"), CREDENTIAL_MANAGER)

    def test_set_keeps_the_value_readable_and_off_disk(self):
        cfg = Config()
        cfg.set("output", "directory", self.out)
        cfg.set("diarization", "hf_token", "hf_abc")
        self.assertEqual(cfg.get("diarization", "hf_token"), "hf_abc")
        self.assertNotIn("hf_abc", self.file.read_text(encoding="utf-8"))
        self.assertEqual(Config().get("diarization", "hf_token"), "hf_abc")

    def test_plain_text_settings_are_migrated_on_load(self):
        self._write({
            "diarization": {"hf_token": "hf_abc"},
            "ai": {"api_key": "sk-1",
                   "provider_settings": {"claude": {"api_key": "sk-1", "model": "m"}}},
        })
        cfg = Config()
        self.assertEqual(cfg.get("ai", "api_key"), "sk-1")
        text = self.file.read_text(encoding="utf-8")
        self.assertNotIn("sk-1", text)
        self.assertNotIn("hf_abc", text)
        self.assertEqual(self.manager.entries["ai:claude"], "sk-1")
        self.assertEqual(self._on_disk()["ai"]["provider_settings"]["claude"]["model"], "m")

    def test_settings_without_secrets_are_not_rewritten_on_load(self):
        self._write({"transcription": {"model_size": "small"}})
        before = self.file.read_text(encoding="utf-8")
        Config()
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)

    def test_changing_the_store_moves_the_secrets(self):
        cfg = Config()
        cfg.set("output", "directory", self.out)
        cfg.set("diarization", "hf_token", "hf_abc")
        cfg.set("general", "secret_store", SETTINGS_FILE)
        self.assertEqual(self.manager.entries, {})
        self.assertTrue(self._on_disk()["diarization"]["hf_token"].startswith(DPAPI_PREFIX))
        self.assertEqual(Config().get("diarization", "hf_token"), "hf_abc")
        cfg.set("general", "secret_store", CREDENTIAL_MANAGER)
        self.assertEqual(self._on_disk()["diarization"]["hf_token"], PLACEHOLDER)
        self.assertEqual(self.manager.entries["hf_token"], "hf_abc")

    def test_migration_failure_never_loses_the_key(self):
        self._write({"diarization": {"hf_token": "hf_abc"}})
        self.manager.fail_writes = True
        with patch.object(credentials, "protect", side_effect=OSError("no dpapi")):
            cfg = Config()
        self.assertEqual(cfg.get("diarization", "hf_token"), "hf_abc")
        self.assertEqual(self._on_disk()["diarization"]["hf_token"], "hf_abc")

    def test_migration_scrubs_the_corrupt_file_backup(self):
        backup = self.file.parent / "settings.json.bak"
        backup.write_text('{"diarization": {"hf_token": "hf_abc"}, "x": {tru',
                          encoding="utf-8")
        self._write({"diarization": {"hf_token": "hf_abc"}})
        Config()
        text = backup.read_text(encoding="utf-8")
        self.assertNotIn("hf_abc", text)
        self.assertIn('"x": {tru', text)


if __name__ == "__main__":
    unittest.main()
