@echo off
REM Run CleanUp! Modern CLI from source (passes all arguments through)
cd /d "%~dp0"
python run.py %*
exit /b %ERRORLEVEL%
