@echo off
setlocal
pushd "%~dp0" || exit /b 1
set PYTHONDONTWRITEBYTECODE=1
python -B -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
    py -3 -B -m scs.launcher --results
) else (
    python -B -m scs.launcher --results
)
if errorlevel 1 (
    echo Run Check-Setup.cmd for help, or open docs\local-lab.html
    pause
    popd
    exit /b 1
)
popd
endlocal
