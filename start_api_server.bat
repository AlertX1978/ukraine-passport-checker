@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"

"%PYTHON%" -c "import flask, playwright" >nul 2>&1
if errorlevel 1 (
    echo Install Python and run "%PYTHON%" -m pip install -r requirements.txt
    pause
    popd
    exit /b 1
)

echo Press Ctrl+C to stop the API.
"%PYTHON%" api_server.py
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
popd
exit /b %RESULT%
