@echo off
rem SPDX-License-Identifier: EUPL-1.2
setlocal DisableDelayedExpansion
if "%~1"=="" goto usage
if /I not "%~f1"=="%~1" goto usage
if "%~2"=="" goto usage
if /I not "%~f2"=="%~2" goto usage
if not "%~3"=="" goto usage
"%~1\Scripts\python.exe" -I -B "%~dp0source_launcher.py" start --private-root "%~2"
exit /b %errorlevel%
:usage
echo Usage: start_windows.bat ABSOLUTE_EXISTING_VENV ABSOLUTE_EXISTING_PRIVATE_STATE_DIR 1>&2
exit /b 2
