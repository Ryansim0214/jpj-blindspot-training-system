@echo off
setlocal
cd /d "%~dp0"
call "%~dp0scripts\python312.cmd"
if errorlevel 1 goto failed
"%JPJ_PYTHON%" %JPJ_PY_ARGS% "%~dp0scripts\windows_tools.py" backup
if errorlevel 1 goto failed
pause
exit /b 0
:failed
pause
exit /b 1
