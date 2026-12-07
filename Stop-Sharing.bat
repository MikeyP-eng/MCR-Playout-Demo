@echo off
rem Double-click to turn off the public link. The demo keeps running.
cd /d "%~dp0"
docker compose --profile share rm -s -f share-tunnel share-gate
echo.
echo Sharing stopped. The public link no longer works.
pause
