@echo off
cd /d "%~dp0"
py -3 -m jotune.app %*
pause
