@echo off
title MT5 Copy Trade - HOST GUI
cd /d "%~dp0"

set "PY_CMD=python"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.13 --version >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=py -3.13"
    )
)

echo Starting MT5 Copy Trade Host Tkinter GUI (%PY_CMD%)...
%PY_CMD% host_gui.py %*
pause
