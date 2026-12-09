@echo off
chcp 65001 >nul
setlocal
rem Silent start: the server runs in the background, logs go to logs\
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -Action start
if errorlevel 1 (
    echo.
    echo Startup failed. Check the messages above or the files in logs\.
    pause
) else (
    ping -n 3 127.0.0.1 >nul
)
endlocal
