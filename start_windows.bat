@echo off
setlocal
cd /d "%~dp0"
call "%~dp0scripts\python312.cmd"
if errorlevel 1 goto failed
"%JPJ_PYTHON%" %JPJ_PY_ARGS% -c "import uvicorn" >nul 2>&1
if errorlevel 1 (
    echo Uvicorn is missing. Install the project requirements in the selected Python environment.
    echo "%JPJ_PYTHON%" %JPJ_PY_ARGS% -m pip install -r requirements.txt
    goto failed
)
if not defined CAMERA_INDEX set "CAMERA_INDEX=0"
"%JPJ_PYTHON%" %JPJ_PY_ARGS% -c "import os,sys; sys.exit(os.environ['CAMERA_INDEX'] not in list('01234'))"
if errorlevel 1 (
    echo CAMERA_INDEX must be 0, 1, 2, 3 or 4.
    goto failed
)
echo Starting with Camera %CAMERA_INDEX%. For a closed laptop camera, set CAMERA_INDEX=1 for a USB webcam.
echo Opening http://127.0.0.1:8000 when the application is ready. Press Ctrl+C here to stop.
start "" /b "%JPJ_PYTHON%" %JPJ_PY_ARGS% "%~dp0scripts\windows_tools.py" open-browser
"%JPJ_PYTHON%" %JPJ_PY_ARGS% -m uvicorn main:app --host 127.0.0.1 --port 8000
if errorlevel 1 goto failed
exit /b 0
:failed
pause
exit /b 1
