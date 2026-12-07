@echo off
rem Double-click to wipe the demo (schedule, uploaded media, settings volumes) and start fresh next time.
cd /d "%~dp0"
set /p ok=This deletes the demo schedule and uploaded media. Type YES to continue: 
if /i not "%ok%"=="YES" goto :eof
docker compose --profile share down -v
echo Reset done. Run Start-Demo to start fresh.
pause
