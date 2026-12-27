@echo off
setlocal
set "AIDD_SOFTWARE_GL=1"
start "" /D "%~dp0" "%~dp0AIDD_CADD_Workbench.exe"
exit /b 0
