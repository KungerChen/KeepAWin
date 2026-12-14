@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1"
echo [1/3] Checking Python 3.13 x64 and Node.js...
where.exe npm.cmd >nul 2>&1 || goto :node
node.exe -e "const [major,minor]=process.versions.node.split('.').map(Number);process.exit((major===20&&minor>=19)||(major===22&&minor>=12)||major>22?0:1)" >nul 2>&1
if errorlevel 1 goto :node
if exist ".venv\Scripts\python.exe" goto :check
py.exe -3.13 -c "import sys" >nul 2>&1
if errorlevel 1 goto :fallback
py.exe -3.13 -m venv .venv
if errorlevel 1 goto :failed
goto :check
:fallback
python.exe -c "import sys;sys.exit(sys.version_info[:2]!=(3,13))" >nul 2>&1
if errorlevel 1 goto :python
python.exe -m venv .venv
if errorlevel 1 goto :failed
:check
".venv\Scripts\python.exe" -c "import sys,platform;sys.exit(sys.version_info[:2]!=(3,13) or platform.machine().upper()!='AMD64' or sys.maxsize<2**32)"
if errorlevel 1 goto :python
echo [2/3] Installing Python packages...
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt
if errorlevel 1 goto :failed
echo [3/3] Building the local interface...
pushd web
call npm.cmd ci --ignore-scripts --no-audit --no-fund
if errorlevel 1 goto :webfailed
call npm.cmd run build
if errorlevel 1 goto :webfailed
popd
echo Ready. Open KeepAWin-Tour.cmd for a sample journal or KeepAWin.cmd for your own.
exit /b 0

:webfailed
popd
goto :failed
:node
echo Install Node.js 22.12 or later with npm, then run Setup.cmd again.
goto :failed
:python
echo Use Python 3.13 x64. If .venv already exists, check its Python version.
:failed
echo Setup stopped. See the message above.
if /i not "%~1"=="--no-pause" pause
exit /b 1
