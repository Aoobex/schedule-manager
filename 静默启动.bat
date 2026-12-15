@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not defined SCHEDULE_PORT set "SCHEDULE_PORT=5000"
set "RUNDIR=%ROOT%\.run"
if not exist "%RUNDIR%" mkdir "%RUNDIR%" 2>nul
set "LOCK=%RUNDIR%\server-%SCHEDULE_PORT%.lock"
set "PYCACHE=%RUNDIR%\pythonw.txt"

rem 文件锁被占用 = 已在运行，直接返回
set "RUNNING="
2>nul (>>"%LOCK%" echo.) || set "RUNNING=1"
if defined RUNNING exit /b 0

if not exist "%PYCACHE%" goto discover
set /p PYW=<"%PYCACHE%"
if not exist "%PYW%" goto discover
goto launch

:discover
rem 首次运行：用 PATH 里的 Python 快速探测（约 0.2-0.5 秒），失败再交给 PowerShell
set "PY="
for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY goto setup
"%PY%" -c "import flask, flask_sqlalchemy, flask_login" >nul 2>nul
if errorlevel 1 goto setup
for %%D in ("%PY%") do set "PYW=%%~dpDpythonw.exe"
if not exist "%PYW%" goto setup
>"%PYCACHE%" echo %PYW%

:launch
if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"
>"%LOCK%" echo.
set "SCHEDULE_LOG_FILE=%ROOT%\logs\server-%SCHEDULE_PORT%.log"
set "SCHEDULE_PID_FILE=%RUNDIR%\server-%SCHEDULE_PORT%.pid"
set "SCHEDULE_LOCK_FILE=%LOCK%"
start "" /d "%ROOT%" "%PYW%" -u "%ROOT%\app.py" >nul 2>nul
exit /b 0

:setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\start.ps1" -Action start -Port %SCHEDULE_PORT%
exit /b %ERRORLEVEL%
