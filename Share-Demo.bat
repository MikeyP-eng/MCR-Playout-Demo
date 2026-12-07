@echo off
rem Double-click to give the running demo a password-protected public link (free Cloudflare tunnel).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\share.ps1"
echo.
pause
