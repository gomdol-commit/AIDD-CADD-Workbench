@echo off
setlocal
set "PS1=%~dp0payload\install.ps1"
if not exist "%PS1%" (
    echo [ERROR] Missing payload\install.ps1
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [ERROR] Installation failed. Exit code: %RC%
    pause
    exit /b %RC%
)
exit /b 0
