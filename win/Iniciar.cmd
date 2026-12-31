@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
    python start.py %*
) else (
    py -3 start.py %*
)
if errorlevel 1 (
    echo Se necesita Python 3.11 o posterior con Tcl/Tk y acceso a Internet la primera vez.
    pause
    exit /b 1
)
