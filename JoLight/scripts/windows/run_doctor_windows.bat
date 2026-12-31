@echo off
rem SPDX-License-Identifier: EUPL-1.2
setlocal DisableDelayedExpansion
if "%~1"=="" goto usage
if /I not "%~f1"=="%~1" goto usage
if not "%~2"=="" goto usage
"%~1\Scripts\python.exe" -I -B "%~dp0source_launcher.py" doctor
exit /b %errorlevel%
:usage
echo Usage: run_doctor_windows.bat ABSOLUTE_EXISTING_VENV 1>&2
exit /b 2
