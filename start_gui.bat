@echo off
setlocal
pushd "%~dp0" || exit /b 1

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" gui_app.py
) else (
    where py >nul 2>nul
    if errorlevel 1 (
        python gui_app.py
    ) else (
        py -3 gui_app.py
    )
)
if errorlevel 1 (
    echo Startup failed. Check Python and the installed requirements.
    popd
    pause
    exit /b 1
)
popd
exit /b 0
