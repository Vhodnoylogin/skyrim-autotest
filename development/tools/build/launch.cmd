@echo off
setlocal DisableDelayedExpansion
set "runtime=%~dp0python\python.exe"
if not exist "%runtime%" (
  echo Missing embedded Python. Reinstall the complete Skyrim Autotest archive. 1>&2
  exit /b 2
)
if "%~1"=="" goto start
"%runtime%" -I -B "%~dp0run.py" @command@%*
exit /b %errorlevel%

:start
"%runtime%" -I -B "%~dp0run.py" @default@
set "rc=%errorlevel%"
echo.
echo See START-HERE.md in this folder for instructions.
pause
exit /b %rc%
