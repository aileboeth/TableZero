@echo off
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
if errorlevel 1 (
    echo.
    echo [TableZero] Exited with error code %errorlevel%.
    echo [TableZero] Check data\logs\server.log for troubleshooting details.
    pause
    exit /b %errorlevel%
)
exit /b 0
