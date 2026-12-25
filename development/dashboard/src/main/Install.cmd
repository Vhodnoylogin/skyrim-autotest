@echo off
setlocal DisableDelayedExpansion
"%~dp0app\python\python.exe" -I -B "%~dp0install.py" %*
set "rc=%errorlevel%"
if "%~1"=="" pause
exit /b %rc%
