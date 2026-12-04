@echo off
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop.ps1" %*
if errorlevel 1 (
    echo.
    echo [TableZero] Stop script exited with error code %errorlevel%.
    pause
    exit /b %errorlevel%
)
exit /b 0
