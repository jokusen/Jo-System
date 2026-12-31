@echo off
rem SPDX-License-Identifier: EUPL-1.2
setlocal DisableDelayedExpansion
if "%~1"=="" goto usage
if /I not "%~f1"=="%~1" goto usage
if "%~2"=="" goto usage
if /I not "%~f2"=="%~2" goto usage
if not "%~3"=="" goto usage
"%~2" -I -B "%~dp0source_launcher.py" install --venv "%~1"
exit /b %errorlevel%
:usage
echo Usage: install_windows.bat ABSOLUTE_NEW_VENV ABSOLUTE_BASE_PYTHON_EXE 1>&2
exit /b 2
