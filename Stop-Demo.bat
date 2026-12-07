@echo off
rem Double-click to stop the demo. Schedule, media and settings are kept.
cd /d "%~dp0"
docker compose --profile share down
echo.
echo Demo stopped. Run Start-Demo to start it again.
pause
