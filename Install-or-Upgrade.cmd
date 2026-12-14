@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONDONTWRITEBYTECODE=1"
python -B -c "import tkinter,sys;sys.exit(sys.version_info < (3,11))" >nul 2>nul
if errorlevel 1 (
    py -3 -B -c "import tkinter,sys;sys.exit(sys.version_info < (3,11))" >nul 2>nul
    if errorlevel 1 goto missing
    py -3 -B -m scs.launcher --manage
) else (
    python -B -m scs.launcher --manage
)
if errorlevel 1 goto missing
popd
exit /b 0
:missing
echo Install Python 3.11+ with Tcl/Tk, extract the full bundle, and run Check-Setup.cmd.
popd
pause
exit /b 1
