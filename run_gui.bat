@echo off
REM Launch CleanUp! Modern GUI from source
cd /d "%~dp0"
start "" pythonw run.py %*
if errorlevel 1 (
  python run.py %*
)
