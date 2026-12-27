@echo off
chcp 65001 >nul
set CONDA=C:\ProgramData\anaconda3\Scripts\conda.exe
set ENV=aidd_cadd
cd /d "%~dp0"
echo Starting AIDD/CADD Workbench (%ENV%, activated via conda run)...
"%CONDA%" run -n %ENV% python "%~dp0main.py"
if errorlevel 1 (
  echo.
  echo [ERROR] Application exited with a non-zero code.
  pause
)
