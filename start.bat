@echo off
cd /d "%~dp0"

:: TalkTrack launcher.
:: Preferred path: uv manages an isolated .venv from pyproject.toml / uv.lock,
:: so dependencies never pollute your global Python install.
::
:: Either path activates the project .venv, then launches main.py with the venv
:: pythonw. The custom taskbar icon comes from the in-app Start Menu shortcut
:: (offered on first run, or Help > Add to Start Menu), which targets this same
:: venv interpreter.

where uv >nul 2>&1
if not %errorlevel%==0 goto :pip_fallback

:: --- uv path ---
if not exist ".venv\" (
    echo ============================================
    echo   TalkTrack - First Time Setup ^(uv^)
    echo ============================================
    echo.
    echo Creating an isolated environment and installing
    echo dependencies with uv. This only happens once and
    echo may take a few minutes.
    echo.
    uv sync
    if errorlevel 1 (
        echo.
        echo Failed to sync dependencies with uv. Check the output above.
        pause
        exit /b 1
    )
    echo.
    echo Dependencies installed. Launching TalkTrack...
    echo.
)
call ".venv\Scripts\activate.bat"

:: Verify core deps — repair if broken. --inexact preserves on-demand AI
:: packages (anthropic, openai, etc.) and we detect+preserve the cuda extra
:: when already installed, so a repair never downgrades CUDA torch. (#112)
python -c "import PyQt6, sounddevice, numpy" 2>nul
if errorlevel 1 goto :uv_repair
goto :launch

:pip_fallback
:: Fallback: uv not installed. Use a LOCAL venv with pip (still no global pollution).
echo uv was not found on PATH. Install it for the best experience:
echo   https://docs.astral.sh/uv/getting-started/installation/
echo.
echo Falling back to a local virtual environment via pip...
echo.

if not exist ".venv\" (
    python -m venv .venv
    if errorlevel 1 (
        echo Failed to create virtual environment. Is Python installed?
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
python -c "import PyQt6, sounddevice, numpy" 2>nul
if errorlevel 1 (
    echo Installing dependencies into .venv...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Failed to install dependencies. Check the output above.
        pause
        exit /b 1
    )
)
goto :launch

:uv_repair
echo.
echo Core dependencies missing or broken. Repairing...
echo.
:: Detect CUDA torch to preserve it; default to cpu if undetectable.
set "UV_EXTRA=cpu"
python -c "import torch; exit(0 if '+cu' in torch.__version__ else 1)" 2>nul
if not errorlevel 1 set "UV_EXTRA=cuda"
echo Repairing with: uv sync --inexact --extra %UV_EXTRA%
uv sync --inexact --extra %UV_EXTRA%
if errorlevel 1 (
    echo.
    echo Repair failed. Check the output above.
    pause
    exit /b 1
)
goto :launch

:launch
:: .venv is active here, so `pythonw` resolves to .venv\Scripts\pythonw.exe.
start "" /b pythonw main.py
goto :eof
