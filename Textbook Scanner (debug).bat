@echo off
title Textbook Scanner
cd /d "%~dp0"
echo Starting Textbook Scanner...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
if errorlevel 1 (
  echo.
  echo The app stopped with an error. Press any key to close.
  pause >nul
)
