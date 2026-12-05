@echo off
cd /d "%~dp0"

:: TalkTrack debug launcher — same environment as start.bat, but runs with a
:: console window (python, not pythonw) so log output is visible.

where uv >nul 2>&1
if not %errorlevel%==0 goto :pip_fallback

:: --- uv path ---
if not exist ".venv\" (
    echo Creating isolated environment with uv...
    uv sync
    if errorlevel 1 (
        echo.
        echo Failed to sync dependencies with uv. Check the output above.
        pause
        exit /b 1
    )
)
call ".venv\Scripts\activate.bat"

:: Verify core deps — repair if broken. --inexact preserves on-demand AI
:: packages; detect+preserve CUDA torch. (#112)
python -c "import PyQt6, sounddevice, numpy" 2>nul
if errorlevel 1 goto :uv_repair
goto :launch

:pip_fallback
:: Fallback: uv not installed. Use a LOCAL venv with pip (no global pollution).
echo uv was not found on PATH. Falling back to a local venv via pip...
echo Install uv for the best experience: https://docs.astral.sh/uv/getting-started/installation/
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
python main.py
if errorlevel 1 (
    echo.
    echo TalkTrack exited with an error. Check the output above.
    pause
)
goto :eof
