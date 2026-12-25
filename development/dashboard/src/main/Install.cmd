@echo off
setlocal DisableDelayedExpansion
"%~dp0app\python\python.exe" -I -B "%~dp0install.py" %*
exit /b %errorlevel%
