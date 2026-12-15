@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not defined SCHEDULE_PORT set "SCHEDULE_PORT=5000"
set "RUNDIR=%ROOT%\.run"
if not exist "%RUNDIR%" mkdir "%RUNDIR%" 2>nul
set "LOCK=%RUNDIR%\server-%SCHEDULE_PORT%.lock"

if /i "%~1"=="/status" goto status

:menu
call :check
cls
echo.
echo === 日程管理系统 ===
echo 目录: %ROOT%
echo 地址: http://127.0.0.1:%SCHEDULE_PORT%
if defined RUNNING (
    echo 状态: 运行中
) else (
    echo 状态: 未运行
)
echo.
if defined RUNNING (
    echo   1^) 启动项目      （已在运行，不可用）
    echo   2^) 关闭项目
) else (
    echo   1^) 启动项目
    echo   2^) 关闭项目      （当前未运行，不可用）
)
echo   Q^) 退出
echo.
choice /c 12Q /n /m "请选择: "
if errorlevel 3 exit /b 0
if errorlevel 2 goto stop
if errorlevel 1 goto start

:start
if defined RUNNING (
    echo.
    echo 项目已在运行，无需重复启动。
    pause >nul
    goto menu
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\start.ps1" -Action start -Port %SCHEDULE_PORT%
pause >nul
goto menu

:stop
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\start.ps1" -Action stop -Port %SCHEDULE_PORT%
pause >nul
goto menu

:status
call :check
if defined RUNNING (echo RUNNING) else (echo STOPPED)
exit /b 0

:check
set "RUNNING="
2>nul (>>"%LOCK%" echo.) || set "RUNNING=1"
exit /b 0
