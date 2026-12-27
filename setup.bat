@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
if not defined BETTER_MPV_MPV_EXE if not defined MPV_EXE if exist "mpv.local" set /p "BETTER_MPV_MPV_EXE="<"mpv.local"
if exist ".venv\Scripts\python.exe" goto install
if exist ".venv" (
    echo This .venv folder is incomplete. Check it before retrying setup.
    goto failed
)
py -3.12 -V >nul 2>&1
if errorlevel 1 (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
    if errorlevel 1 (
        echo Install Python 3.12 for Windows, then run setup.bat again.
        goto failed
    )
    python -m venv .venv
) else (
    py -3.12 -m venv .venv
)
if errorlevel 1 goto failed

:install
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r app\requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -B -c "from PySide6 import QtQuick, QtQuickControls2, QtNetwork"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -B -c "import sys; sys.path.insert(0, 'app'); from player import resolve_mpv_exe; import os,shutil,sys; p=resolve_mpv_exe(); sys.exit(not (os.path.isfile(p) or shutil.which(p)))" >nul 2>&1
if errorlevel 1 echo For playback, put the full path to mpv.exe in mpv.local next to start.bat.
".venv\Scripts\python.exe" -B app\shader_assets.py
if errorlevel 1 echo Warning: Optional shader setup failed. Run setup.bat again to retry.
if /i "%~1"=="--ci" goto ready
if /i "%~1"=="--install" goto integrate
echo Optional integration installs mpv scripts, background history, intro lookup and a desktop shortcut.
echo Existing replaced files will be backed up. Keep this folder in place.
choice /C YN /M "Install the mpv integration"
if errorlevel 2 goto ready
if not errorlevel 1 goto ready
:integrate
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1"
if errorlevel 1 goto failed
:ready
echo Ready. Double-click start.bat to open better-mpv.
popd
if /i not "%~1"=="--ci" pause
exit /b 0

:failed
echo Setup failed. Check the message above.
popd
if /i not "%~1"=="--ci" pause
exit /b 1
