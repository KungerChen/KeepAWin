@echo off
setlocal
cd /d "%~dp0"
call "%~dp0KeepAWin.cmd" --demo %*
