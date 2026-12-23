@echo off
title MT5 Copy Trade - Install SLAVE Requirements
cd /d "%~dp0"

set "PY_CMD=python"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.13 --version >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=py -3.13"
    )
)

echo ========================================================
echo   MT5 Copy Trade - Cai dat thu vien cho SLAVE
echo   Python su dung: %PY_CMD%
echo ========================================================
echo.

%PY_CMD% --version
if %errorlevel% neq 0 (
    echo [LOI] Khong tim thay Python. Vui long cai Python 3.10 - 3.13 64-bit.
    pause
    exit /b 1
)

echo.
echo [1/2] Nang cap pip...
%PY_CMD% -m pip install --upgrade pip

echo.
echo [2/2] Cai dat thu vien tu requirements.txt...
%PY_CMD% -m pip install -r requirements.txt

if %errorlevel% neq 0 (
    echo.
    echo [CANH BAO] Mot so thu vien khong cai duoc - thuong do MetaTrader5 chua ho tro ban Python qua moi.
    echo Goi y: Cai Python 3.13 64-bit roi chay lai file nay.
    pause
    exit /b 1
)

echo.
echo ========================================================
echo   Cai dat HOAN TAT! Ban co the chay start_slave.bat
echo ========================================================
pause
