@echo off
setlocal
set "PS1=%~dp0scripts\check_assets.ps1"
if not exist "%PS1%" (
    echo [ERROR] Missing scripts\check_assets.ps1
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
