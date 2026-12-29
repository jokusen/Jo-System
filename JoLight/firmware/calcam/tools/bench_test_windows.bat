@echo off
setlocal
set "HOST=%~1"
if "%HOST%"=="" set "HOST=192.168.4.1"

echo JoLight CalCam Benchtest fuer %HOST%
echo.
python "%~dp0bench_test.py" --host "%HOST%"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo CalCam Benchtest erfolgreich.
) else (
  echo CalCam Benchtest FEHLGESCHLAGEN. Rueckgabecode %RC%.
)
echo.
pause
exit /b %RC%
