@echo off
setlocal
pushd "%~dp0..\app" || exit /b 1
set "PY=..\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Run setup.bat first.
    goto failed
)
set "TMDB_BEARER_TOKEN="
set "OMDB_API_KEY="
if not defined BETTER_MPV_MPV_EXE if exist "..\mpv.local" set /p "BETTER_MPV_MPV_EXE="<"..\mpv.local"
set "QT_QPA_PLATFORM=offscreen"
set "QT_QUICK_BACKEND=software"
set "QT_SCALE_FACTOR=1"
"%PY%" -B -X utf8 -m unittest discover -s tests -p "test_*.py" -v
if errorlevel 1 goto failed
"%PY%" -B -X utf8 tests\startup_check.py
if errorlevel 1 goto failed
"%PY%" -B -X utf8 tests\pipe_lifecycle.py
if errorlevel 1 goto failed
echo Windows checks passed.
popd
if /i not "%~1"=="--ci" pause
exit /b 0

:failed
echo Windows checks failed.
popd
if /i not "%~1"=="--ci" pause
exit /b 1
