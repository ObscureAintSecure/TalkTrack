"""Optional packages that are installed but broken are detected and repaired (#87, #94)."""
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

from app.utils import package_installer
from app.utils.package_installer import check_package, package_state, is_package_installed


def _importing(result):
    """Patch import_module to return a module or raise an exception."""
    effect = result if isinstance(result, BaseException) else None
    return patch.object(
        package_installer.importlib, "import_module",
        side_effect=effect, return_value=None if effect else result,
    )


def _module(**attrs):
    mod = types.ModuleType("fake")
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


class TestPackageState(unittest.TestCase):

    def test_ok_when_entry_symbol_is_there(self):
        with _importing(_module(Llama=object)):
            self.assertEqual(package_state("local"), "ok")
            self.assertTrue(is_package_installed("local"))

    def test_missing_when_the_package_is_not_found(self):
        with _importing(ModuleNotFoundError("No module named 'llama_cpp'", name="llama_cpp")):
            self.assertEqual(package_state("local"), "missing")
            self.assertFalse(is_package_installed("local"))

    def test_missing_for_a_dotted_import_whose_root_is_absent(self):
        with _importing(ModuleNotFoundError("No module named 'google'", name="google")):
            self.assertEqual(package_state("gemini"), "missing")

    def test_damaged_when_gutted_to_an_empty_namespace(self):
        """#87: import llama_cpp succeeds, but Llama is gone."""
        with _importing(_module()):
            state, detail = check_package("local")
        self.assertEqual(state, "damaged")
        self.assertIn("Llama", detail)

    def test_damaged_when_a_dependency_is_missing(self):
        with _importing(ModuleNotFoundError("No module named 'httpx'", name="httpx")):
            self.assertEqual(package_state("claude"), "damaged")

    def test_damaged_on_native_load_failures(self):
        """#94: these are not ImportError and used to crash Settings."""
        for exc in (OSError("[WinError 126] The specified module could not be found"),
                    ImportError("DLL load failed while importing _core"),
                    RuntimeError("Failed to load shared library"),
                    AttributeError("partially initialized module")):
            with _importing(exc):
                state, detail = check_package("local")
            self.assertEqual(state, "damaged", exc)
            self.assertIn(str(exc), detail)

    def test_unknown_provider_needs_no_package(self):
        self.assertEqual(package_state("none"), "ok")

    def test_every_package_names_its_entry_symbol(self):
        self.assertEqual(set(package_installer.ENTRY_SYMBOLS),
                         set(package_installer.PROVIDER_PACKAGES))

    def test_damaged_module_is_forgotten_so_a_repair_is_seen(self):
        broken = _module()
        with patch.dict(sys.modules, {"llama_cpp": broken, "llama_cpp.lib": broken}), \
                _importing(broken):
            package_state("local")
            self.assertNotIn("llama_cpp", sys.modules)
            self.assertNotIn("llama_cpp.lib", sys.modules)


class TestForceReinstall(unittest.TestCase):

    class _Result:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def _run(self, **kwargs):
        with patch.object(package_installer.importlib.util, "find_spec", return_value=object()), \
                patch.object(package_installer.subprocess, "run", return_value=self._Result()) as run:
            ok, _ = package_installer.install_package("llama-cpp-python>=0.3.0", **kwargs)
        return ok, [call.args[0] for call in run.call_args_list]

    def test_plain_install_is_one_command_without_force(self):
        ok, cmds = self._run()
        self.assertTrue(ok)
        self.assertEqual(len(cmds), 1)
        self.assertNotIn("--force-reinstall", cmds[0])

    def test_repair_reinstalls_only_that_package_then_fills_dependencies(self):
        """--force-reinstall alone would also reinstall numpy and friends."""
        ok, cmds = self._run(force_reinstall=True)
        self.assertTrue(ok)
        self.assertEqual(len(cmds), 2)
        self.assertIn("--force-reinstall", cmds[0])
        self.assertIn("--no-deps", cmds[0])
        self.assertNotIn("--force-reinstall", cmds[1])
        self.assertEqual(cmds[0][-1], "llama-cpp-python>=0.3.0")

    def test_repair_stops_when_the_reinstall_fails(self):
        class Failed:
            returncode = 1
            stdout = ""
            stderr = "boom"
        with patch.object(package_installer.importlib.util, "find_spec", return_value=object()), \
                patch.object(package_installer.subprocess, "run", return_value=Failed()) as run:
            ok, output = package_installer.install_package("x", force_reinstall=True)
        self.assertFalse(ok)
        self.assertEqual(output, "boom")
        self.assertEqual(run.call_count, 1)


class TestSettingsRepair(unittest.TestCase):

    def _install(self, state, answer_yes=True):
        from app.ui import settings_dialog
        stub = MagicMock()
        box = settings_dialog.QMessageBox
        with patch.object(package_installer, "check_package", return_value=(state, "no Llama")), \
                patch.object(package_installer, "install_package", return_value=(True, "")) as install, \
                patch.object(settings_dialog, "QApplication"), \
                patch.object(box, "question",
                             return_value=box.StandardButton.Yes if answer_yes
                             else box.StandardButton.No) as question:
            ready = settings_dialog.SettingsDialog._install_provider_package(stub, "local")
        return ready, install, question

    def test_ok_needs_nothing(self):
        ready, install, question = self._install("ok")
        self.assertTrue(ready)
        install.assert_not_called()
        question.assert_not_called()

    def test_missing_installs_without_force(self):
        ready, install, question = self._install("missing")
        self.assertTrue(ready)
        self.assertFalse(install.call_args.kwargs["force_reinstall"])

    def test_damaged_says_broken_and_force_reinstalls(self):
        ready, install, question = self._install("damaged")
        self.assertTrue(ready)
        self.assertTrue(install.call_args.kwargs["force_reinstall"])
        self.assertIn("broken", question.call_args[0][2])

    def test_declining_installs_nothing(self):
        ready, install, _ = self._install("damaged", answer_yes=False)
        self.assertFalse(ready)
        install.assert_not_called()

    def test_status_label_reports_a_broken_package(self):
        from app.ui import settings_dialog
        stub = MagicMock()
        with patch.object(package_installer, "check_package", return_value=("damaged", "no Llama")):
            settings_dialog.SettingsDialog._check_provider_package(stub, "local")
        self.assertIn("broken", stub.ai_package_label.setText.call_args[0][0])


class TestLocalProviderError(unittest.TestCase):

    def _provider(self):
        from app.ai.local_provider import LocalProvider
        return LocalProvider("model.gguf")

    def test_gutted_package_gives_a_clear_error(self):
        with patch.dict(sys.modules, {"llama_cpp": _module()}):
            with self.assertRaises(RuntimeError) as ctx:
                self._provider()._get_llm()
        self.assertIn("Settings", str(ctx.exception))
        self.assertIn("llama-cpp-python", str(ctx.exception))

    def test_native_load_failure_gives_a_clear_error(self):
        class Native(types.ModuleType):
            @property
            def Llama(self):
                raise OSError("WinError 126")

        with patch.dict(sys.modules, {"llama_cpp": Native("llama_cpp")}):
            with self.assertRaises(RuntimeError) as ctx:
                self._provider()._get_llm()
        self.assertIn("WinError 126", str(ctx.exception))


class TestStatusPanelCheck(unittest.TestCase):

    def _check(self, provider, state):
        from app.utils.dependency_checker import DependencyChecker
        config = MagicMock()
        config.get.return_value = provider
        with patch.object(package_installer, "check_package",
                          return_value=(state, "no Llama")) as check:
            return DependencyChecker(config).check_ai_package(), check

    def test_broken_local_package_is_reported(self):
        result, _ = self._check("local", "damaged")
        self.assertFalse(result["passed"])
        self.assertIn("Settings", result["action"])

    def test_healthy_or_not_yet_installed_passes(self):
        self.assertTrue(self._check("local", "ok")[0]["passed"])
        self.assertTrue(self._check("local", "missing")[0]["passed"])

    def test_cloud_sdks_are_not_imported_at_startup(self):
        result, check = self._check("claude", "damaged")
        self.assertIsNone(result)
        check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
