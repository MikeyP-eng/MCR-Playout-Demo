@echo off
rem Double-click to check a running demo end to end.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\check.ps1"
echo.
pause
