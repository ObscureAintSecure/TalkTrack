"""Ad-hoc package installer for optional AI provider dependencies."""

import importlib
import importlib.util
import shutil
import subprocess
import sys

# Map provider type to (import_name, pip_package, display_name)
PROVIDER_PACKAGES = {
    "claude": ("anthropic", "anthropic>=0.40.0", "Anthropic SDK"),
    "openai": ("openai", "openai>=1.50.0", "OpenAI SDK"),
    "grok": ("openai", "openai>=1.50.0", "OpenAI SDK (used by Grok)"),
    "gemini": ("google.generativeai", "google-generativeai>=0.8.0", "Google Generative AI SDK"),
    "mistral": ("mistralai", "mistralai>=1.0.0", "Mistral AI SDK"),
    "groq": ("groq", "groq>=0.11.0", "Groq SDK"),
    "local": ("llama_cpp", "llama-cpp-python>=0.3.0", "llama.cpp Python bindings"),
    # Not an AI provider: Settings > Transcription installs it when the Intel
    # GPU compute device is chosen. Keep in sync with openvino_whisper.PIP_PACKAGE.
    "openvino": ("openvino_genai", "openvino-genai>=2026.1,<2027", "OpenVINO GenAI"),
}


# The name each package must expose for TalkTrack to use it. A package gutted
# by an interrupted install can still import, as an empty namespace (#87).
ENTRY_SYMBOLS = {
    "claude": "Anthropic",
    "openai": "OpenAI",
    "grok": "OpenAI",
    "gemini": "GenerativeModel",
    "mistral": "Mistral",
    "groq": "Groq",
    "local": "Llama",
    "openvino": "WhisperPipeline",
}


def check_package(provider_type: str) -> tuple[str, str]:
    """(state, detail) for a provider's package. Never raises.

    state is "ok", "missing" (not installed: a plain install fixes it) or
    "damaged" (installed but unusable: needs a forced reinstall). Native
    packages fail to import with OSError and the like, not only ImportError
    (#94), so anything but "the package itself is not there" is damage.
    """
    info = PROVIDER_PACKAGES.get(provider_type)
    if info is None:
        return "ok", ""
    import_name = info[0]
    root = import_name.split(".")[0]
    try:
        module = importlib.import_module(import_name)
        symbol = ENTRY_SYMBOLS.get(provider_type)
        if symbol and getattr(module, symbol, None) is None:
            raise ImportError(f"{import_name} has no {symbol}")
        return "ok", ""
    except ModuleNotFoundError as e:
        if e.name is None or e.name.split(".")[0] == root:
            return "missing", str(e)
        detail = str(e)  # one of its dependencies is gone
    except Exception as e:
        detail = str(e) or type(e).__name__
    # Forget the broken module, or a repair would not be seen until restart.
    for name in [n for n in sys.modules if n == root or n.startswith(root + ".")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    return "damaged", detail


def package_state(provider_type: str) -> str:
    return check_package(provider_type)[0]


def is_package_installed(provider_type: str) -> bool:
    """Whether the provider's package is installed and usable."""
    return package_state(provider_type) == "ok"


def get_package_info(provider_type: str) -> tuple[str, str] | None:
    """Return (pip_package, display_name) for a provider, or None if unknown."""
    info = PROVIDER_PACKAGES.get(provider_type)
    if info is None:
        return None
    return info[1], info[2]


def _install_command(pip_package: str, extra_args=()) -> list[str] | None:
    """Build the install command for the *current* interpreter.

    Always targets ``sys.executable`` so optional SDKs land in the active
    environment (the project's .venv), never the global Python install.

    Prefers pip when it's importable — e.g. a venv created by ``python -m venv``.
    uv-created virtualenvs ship WITHOUT pip, so when pip is missing fall back to
    ``uv pip install --python <sys.executable>``, which installs into this same
    interpreter. Returns ``None`` if neither installer is available.
    """
    if importlib.util.find_spec("pip") is not None:
        return [sys.executable, "-m", "pip", "install", *extra_args, pip_package]
    uv = shutil.which("uv")
    if uv:
        return [uv, "pip", "install", "--python", sys.executable, *extra_args, pip_package]
    return None


def install_package(pip_package: str, force_reinstall: bool = False) -> tuple[bool, str]:
    """Install a package into the current environment. Returns (success, output).

    force_reinstall repairs a damaged package: a plain install skips it,
    because its dist-info still looks intact (#87). Only that package is
    reinstalled (--no-deps), so shared dependencies such as numpy keep their
    versions; a plain install then fills in any dependency that is missing.
    """
    if force_reinstall:
        ok, output = _run_install(pip_package, ("--force-reinstall", "--no-deps"))
        if not ok:
            return ok, output
    return _run_install(pip_package)


def _run_install(pip_package: str, extra_args=()) -> tuple[bool, str]:
    cmd = _install_command(pip_package, extra_args)
    if cmd is None:
        return False, (
            "Neither pip nor uv is available to install packages. "
            "Install uv (https://docs.astral.sh/uv/) and relaunch, or recreate "
            "the environment with pip available."
        )
    try:
        result = subprocess.run(
            cmd,
            # llama-cpp-python can compile from source on Windows; give
            # installs enough headroom instead of failing at 2 minutes.
            capture_output=True, text=True, timeout=900,
        )
        if result.returncode == 0:
            return True, result.stdout
        return False, result.stderr
    except subprocess.TimeoutExpired:
        return False, "Installation timed out."
    except Exception as e:
        return False, str(e)
