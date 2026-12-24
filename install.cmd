@echo off
setlocal DisableDelayedExpansion
rem Explorer's ZIP preview extracts only the file that was double-clicked.
if not exist "%~dp0install.ps1" goto missing
set "PSModulePath="
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "installResult=%errorlevel%"
goto done
:missing
echo install.ps1 is not next to install.cmd. Extract all files from the ZIP first, then run install.cmd again.
set "installResult=1"
:done
if "%~1"=="" if not defined CI pause
exit /b %installResult%
