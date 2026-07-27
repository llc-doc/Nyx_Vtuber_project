@echo off
setlocal
cd /d "%~dp0"

if defined NYX_PYTHON (
    if exist "%NYX_PYTHON%" goto run_python
    echo [Nyx Live] NYX_PYTHON does not exist: "%NYX_PYTHON%"
    goto failed
)

if exist ".venv\Scripts\python.exe" (
    set "NYX_PYTHON=%CD%\.venv\Scripts\python.exe"
    goto run_python
)

where conda >nul 2>nul
if not errorlevel 1 (
    call conda run -n ai_vtuber python -c "import PySide6" >nul 2>nul
    if not errorlevel 1 goto run_conda
)

py -3.10 -c "import PySide6" >nul 2>nul
if not errorlevel 1 goto run_py

python -c "import PySide6" >nul 2>nul
if not errorlevel 1 goto run_default

echo [Nyx Live] No ready Python environment was found.
echo Create .venv and install the UI profile first:
echo   py -3.10 -m venv .venv
echo   .venv\Scripts\python -m pip install -e ".[ui]"
goto failed

:run_python
"%NYX_PYTHON%" scripts\run_live_console.py
goto finished

:run_conda
call conda run -n ai_vtuber python scripts\run_live_console.py
goto finished

:run_py
py -3.10 scripts\run_live_console.py
goto finished

:run_default
python scripts\run_live_console.py
goto finished

:finished
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo [Nyx Live] Startup failed. The message above identifies the missing environment or package.
pause
exit /b 1
