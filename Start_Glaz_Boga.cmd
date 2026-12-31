@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "APP=%~dp0Glaz_Boga_1_3_4.py"
set "PY_EXE="
set "PY_ARGS="
set "MODE="
if /i "%~1"=="--self-test" set "MODE=--self-test"
if /i "%~1"=="--create-shortcut" set "MODE=--create-shortcut"
if not exist "%APP%" (
    echo ERROR: Extract the archive first. Cannot find Glaz_Boga_1_3_4.py.
    pause
    exit /b 1
)
if defined GLAZ_PYTHON if exist "%GLAZ_PYTHON%" call :try "%GLAZ_PYTHON%"
if not defined PY_EXE if exist "%LocalAppData%\Programs\Python\Python314\python.exe" call :try "%LocalAppData%\Programs\Python\Python314\python.exe"
if not defined PY_EXE if exist "%ProgramFiles%\Python314\python.exe" call :try "%ProgramFiles%\Python314\python.exe"
if not defined PY_EXE if exist "%LocalAppData%\Python\pythoncore-3.14-64\python.exe" call :try "%LocalAppData%\Python\pythoncore-3.14-64\python.exe"
if not defined PY_EXE call :try python
if not defined PY_EXE call :try py -3.14
if not defined PY_EXE call :try python3
if not defined PY_EXE (
    echo ERROR: Python 3.14 x64 with Tcl/Tk is required.
    echo Set GLAZ_PYTHON to the full path of the approved python.exe if needed.
    pause
    exit /b 2
)
"%PY_EXE%" %PY_ARGS% -I -X utf8 "%APP%" %MODE%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%

:try
"%~1" %2 -I -c "import sys,tkinter,ctypes;sys.exit(0 if sys.version_info[:2]==(3,14) and ctypes.sizeof(ctypes.c_void_p)==8 else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY_EXE=%~1"
set "PY_ARGS=%2"
exit /b 0
