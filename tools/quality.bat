@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Run setup.bat first.
    goto failed
)
"%PY%" -m ruff check app || goto failed
"%PY%" -X utf8 -m yapf --diff --recursive --exclude "app/tests/*" app || goto failed
"%PY%" -m mypy || goto failed
popd
exit /b 0

:failed
popd
exit /b 1
