@echo off
setlocal enabledelayedexpansion
title MT5 Copy Trade - Build and Package EXE
cd /d "%~dp0"

set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

:: Prefer Python 3.13 (MetaTrader5 supports 3.10 - 3.13)
set "PY_CMD=python"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.13 --version >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=py -3.13"
    )
)

echo ========================================================
echo   MT5 Copy Trade - Build and Package Host / Slave (.exe)
echo   Python: %PY_CMD%
echo ========================================================
echo.

%PY_CMD% --version
if %errorlevel% neq 0 (
    echo [LOI] Khong tim thay Python. Vui long cai Python 3.10 - 3.13 64-bit.
    goto :fail
)

echo [1/4] Kiem tra PyInstaller...
%PY_CMD% -m PyInstaller --version >nul 2>nul
if %errorlevel% neq 0 (
    echo PyInstaller chua duoc cai dat. Dang cai dat PyInstaller...
    %PY_CMD% -m pip install pyinstaller
    if !errorlevel! neq 0 (
        echo [LOI] Khong the cai dat PyInstaller.
        goto :fail
    )
)

set "EXCLUDES=--exclude-module torch --exclude-module transformers --exclude-module scipy --exclude-module matplotlib --exclude-module cv2 --exclude-module PIL --exclude-module pandas --exclude-module onnxruntime --exclude-module sklearn"

if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if exist "release" rmdir /s /q "release"

echo.
echo [2/4] Dang build MT5CopyHost.exe...
%PY_CMD% -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --name MT5CopyHost ^
    --paths Host ^
    --add-data "Host\static;static" ^
    --hidden-import numpy ^
    --hidden-import uvicorn.logging ^
    --hidden-import uvicorn.loops ^
    --hidden-import uvicorn.loops.auto ^
    --hidden-import uvicorn.protocols ^
    --hidden-import uvicorn.protocols.http ^
    --hidden-import uvicorn.protocols.http.auto ^
    --hidden-import uvicorn.protocols.websockets ^
    --hidden-import uvicorn.protocols.websockets.auto ^
    --hidden-import uvicorn.lifespan ^
    --hidden-import uvicorn.lifespan.on ^
    %EXCLUDES% ^
    Host\host_gui.py
if %errorlevel% neq 0 (
    echo [LOI] Build MT5CopyHost.exe that bai.
    goto :fail
)

echo.
echo [3/4] Dang build MT5CopySlave.exe...
%PY_CMD% -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --name MT5CopySlave ^
    --paths Slave ^
    --hidden-import numpy ^
    %EXCLUDES% ^
    Slave\slave_gui.py
if %errorlevel% neq 0 (
    echo [LOI] Build MT5CopySlave.exe that bai.
    goto :fail
)

echo.
echo [4/4] Dang dong goi vao thu muc release\...
mkdir "release\Host" >nul 2>nul
mkdir "release\Slave" >nul 2>nul

copy /y "dist\MT5CopyHost.exe" "release\Host\MT5CopyHost.exe" >nul
copy /y "dist\MT5CopySlave.exe" "release\Slave\MT5CopySlave.exe" >nul

powershell -NoProfile -Command "Compress-Archive -Path 'release\Host\*' -DestinationPath 'release\MT5CopyHost.zip' -Force"
if %errorlevel% neq 0 (
    echo [CANH BAO] Khong tao duoc MT5CopyHost.zip
)
powershell -NoProfile -Command "Compress-Archive -Path 'release\Slave\*' -DestinationPath 'release\MT5CopySlave.zip' -Force"
if %errorlevel% neq 0 (
    echo [CANH BAO] Khong tao duoc MT5CopySlave.zip
)

echo.
echo ========================================================
echo   BUILD and DONG GOI HOAN TAT!
echo   - Host : release\Host\MT5CopyHost.exe
echo   - Slave: release\Slave\MT5CopySlave.exe
echo   - Zip  : release\MT5CopyHost.zip , release\MT5CopySlave.zip
echo ========================================================
if "%NO_PAUSE%"=="0" pause
exit /b 0

:fail
echo.
echo [THAT BAI] Qua trinh build gap loi.
if "%NO_PAUSE%"=="0" pause
exit /b 1
