@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
if not defined BETTER_MPV_MPV_EXE if not defined MPV_EXE if exist "mpv.local" set /p "BETTER_MPV_MPV_EXE="<"mpv.local"
for %%D in (".venv" "..\.venv" "..\..\.venv") do (
    if exist "%%~fD\Scripts\pythonw.exe" (
        "%%~fD\Scripts\python.exe" -B -c "import PySide6; assert PySide6.__version__ == '6.12.1'" >nul 2>&1
        if not errorlevel 1 (
            start "" "%%~fD\Scripts\pythonw.exe" -B "%~dp0app\main.py"
            popd
            exit /b 0
        )
    )
)
python -B -c "import PySide6; assert PySide6.__version__ == '6.12.1'" >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe -B "%~dp0app\main.py"
    popd
    exit /b 0
)
echo Не найден Python с PySide6-Essentials 6.12.1.
echo Запустите setup.bat для установки зависимостей.
popd
pause
exit /b 1
