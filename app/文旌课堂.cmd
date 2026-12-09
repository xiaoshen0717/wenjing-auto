@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal enabledelayedexpansion

set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

rem ---- locate a Python 3 interpreter -------------------------------
set "PYCMD="
where py.exe >nul 2>nul
if not errorlevel 1 set "PYCMD=py -3"
if not defined PYCMD (
  where python.exe >nul 2>nul
  if not errorlevel 1 set "PYCMD=python"
)
if not defined PYCMD (
  echo.
  echo   [X] Python 3 not found.
  echo       Install Python 3.7+ from https://www.python.org/downloads/
  echo       Remember to tick "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)

if not exist "wj_tui.py" (
  echo.
  echo   [X] wj_tui.py not found. Run this from the app folder.
  echo.
  pause
  exit /b 1
)

title Wenjing Classroom - Account and Progress Tool
%PYCMD% wj_tui.py
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
  echo.
  echo   Exit code: %RC%
  echo   If this is unexpected, run:  %PYCMD% wj_app.py doctor
  echo.
  pause
)
endlocal
exit /b 0
