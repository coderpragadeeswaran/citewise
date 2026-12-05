@echo off
REM Double-click to start citewise (opens the browser when ready).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: creating the virtual environment and installing requirements...
  py -3 -m venv .venv || python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" run.py %*
pause
