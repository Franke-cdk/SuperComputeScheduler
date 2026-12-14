@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONDONTWRITEBYTECODE=1"
set "SCS_SETUP_MODE=--window"
if /i "%~1"=="--json" set "SCS_SETUP_MODE=--json"
if not exist "scs\doctor.py" goto missing
if not exist "scs\__init__.py" goto missing

rem Prefer the same Tcl/Tk interpreter as the desktop launchers.
python -B -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_python
py -3 -B -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py
rem A console-only Python can still explain a missing Tk component.
python -B -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_python
py -3 -B -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py
if "%SCS_SETUP_MODE%"=="--json" (
    echo {"schema":1,"ready":false,"checks":[{"check":"python","status":"fail","code":"python_unavailable"}]}
) else (
    echo Install 64-bit Python 3.11 or newer with Tcl/Tk. See docs\local-lab.html
)
goto failed

:missing
if "%SCS_SETUP_MODE%"=="--json" (
    echo {"schema":1,"ready":false,"checks":[{"check":"files","status":"fail","code":"files_missing"}]}
) else (
    echo Extract the entire ZIP first. Keep the scs and docs folders together.
)
goto failed

:use_py
py -3 -B -m scs.doctor %SCS_SETUP_MODE%
goto done

:use_python
python -B -m scs.doctor %SCS_SETUP_MODE%

:done
if errorlevel 1 goto failed
popd
exit /b 0

:failed
if "%SCS_SETUP_MODE%"=="--window" pause
popd
exit /b 1
