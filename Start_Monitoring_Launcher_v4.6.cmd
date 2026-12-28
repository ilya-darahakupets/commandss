@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "SCRIPT=%~dp0Monitoring_Launcher_v4.6.py"
set "PYTHON_EXE="

if not exist "%SCRIPT%" (
  echo ERROR: Monitoring_Launcher_v4.6.py not found.
  pause
  exit /b 1
)

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if not errorlevel 1 set "PYTHON_EXE=python"

if not defined PYTHON_EXE (
  python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PYTHON_EXE=python3"
)

if not defined PYTHON_EXE if exist "%LocalAppData%\Programs\Python\Python314\python.exe" (
  "%LocalAppData%\Programs\Python\Python314\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python314\python.exe"
)

if not defined PYTHON_EXE if exist "%ProgramFiles%\Python314\python.exe" (
  "%ProgramFiles%\Python314\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PYTHON_EXE=%ProgramFiles%\Python314\python.exe"
)

if not defined PYTHON_EXE (
  echo ERROR: Approved Python 3.10+ interpreter not found.
  echo Check with IT for the approved python.exe path.
  pause
  exit /b 1
)

"%PYTHON_EXE%" --version
"%PYTHON_EXE%" "%SCRIPT%"
set "APP_EXIT_CODE=%ERRORLEVEL%"
if not "%APP_EXIT_CODE%"=="0" pause
endlocal & exit /b %APP_EXIT_CODE%
