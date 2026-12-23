@echo off
title MT5 Copy Trade - SLAVE GUI
cd /d "%~dp0"

set "PY_CMD=python"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.13 --version >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=py -3.13"
    )
)

echo Starting MT5 Copy Trade Slave Tkinter GUI (%PY_CMD%)...
%PY_CMD% slave_gui.py %*
pause
