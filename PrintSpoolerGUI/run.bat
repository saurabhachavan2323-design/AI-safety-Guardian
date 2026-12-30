@echo off
setlocal
if not exist spooler_backend.exe call build.bat
if not exist spooler_backend.exe exit /b 1
where python >nul 2>nul
if errorlevel 1 (
  echo ERROR: Python was not found. Install Python 3 and enable Add Python to PATH.
  pause
  exit /b 1
)
python gui.py
if errorlevel 1 pause
