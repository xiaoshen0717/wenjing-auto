@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal

set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

set "PYCMD="
where py.exe >nul 2>nul
if not errorlevel 1 set "PYCMD=py -3"
if not defined PYCMD (
  where python.exe >nul 2>nul
  if not errorlevel 1 set "PYCMD=python"
)
if not defined PYCMD (
  echo   [X] Python 3 not found. https://www.python.org/downloads/
  pause
  exit /b 1
)

set "PORT=8899"
if not "%~1"=="" set "PORT=%~1"

title Wenjing Classroom - Local Panel (close this window to stop)
echo.
echo   Panel:  http://127.0.0.1:%PORT%
echo   Browser opens automatically. Close this window to stop the panel.
echo.

rem Run in the foreground: no detached child, no orphan process.
%PYCMD% wj_app.py web --port %PORT% --open
if errorlevel 1 (
  echo.
  echo   Panel exited with code %ERRORLEVEL%
  pause
)
endlocal
exit /b 0
