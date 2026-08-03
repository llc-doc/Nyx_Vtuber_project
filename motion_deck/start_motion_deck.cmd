@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" run_studio.py
) else (
  py run_studio.py
)
if errorlevel 1 pause
