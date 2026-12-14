@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "HF_HUB_OFFLINE=1"
if not exist ".venv\Scripts\python.exe" goto :missing_python
if not exist "web\dist\index.html" goto :missing_web
".venv\Scripts\python.exe" -m keepawin %*
if errorlevel 1 goto :failed
exit /b 0
:missing_python
echo Missing Python dependencies. Run Setup.cmd first.
goto :failed
:missing_web
echo Web build assets are missing. Run Setup.cmd or build the frontend in the web directory.
:failed
pause
exit /b 1
