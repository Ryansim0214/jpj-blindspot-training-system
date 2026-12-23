@echo off
rem Resolve a Python 3.12 executable in the calling batch file's environment.
set "JPJ_PY_ARGS="
for %%P in ("%~dp0..\.venv\Scripts\python.exe" "%~dp0..\venv\Scripts\python.exe") do (
    if exist "%%~P" (
        "%%~P" -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
        if not errorlevel 1 (
            set "JPJ_PYTHON=%%~P"
            exit /b 0
        )
    )
)
py -3.12 -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if not errorlevel 1 (
    set "JPJ_PYTHON=py"
    set "JPJ_PY_ARGS=-3.12"
    exit /b 0
)
set "JPJ_PYTHON=%LOCALAPPDATA%\Microsoft\WindowsApps\python3.12.exe"
if exist "%JPJ_PYTHON%" (
    "%JPJ_PYTHON%" -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
    if not errorlevel 1 exit /b 0
)
set "JPJ_PYTHON=python"
python -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if not errorlevel 1 exit /b 0
echo Python 3.12 was not found. Install 64-bit Python 3.12 and follow the README.
exit /b 1
