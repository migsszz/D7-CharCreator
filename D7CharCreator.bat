@echo off
cd /d "%~dp0"
set "PY=py -3"
%PY% -c "" >nul 2>nul || set "PY=python"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>nul
if errorlevel 1 (
  echo Python 3.8 or newer is needed. Get it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
%PY% -m d7cc %*
if errorlevel 1 pause
