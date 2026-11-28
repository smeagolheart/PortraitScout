@echo off
rem Starts Portrait Scout. If something is missing, says what and waits, instead of the window just closing.
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python was not found. Portrait Scout needs Python 3.8 or newer:
  echo   https://www.python.org/downloads/  - tick "Add python.exe to PATH" when installing.
  echo.
  pause
  exit /b 1
)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)"
if errorlevel 1 (
  echo This Python is too old. Portrait Scout needs Python 3.8 or newer:
  %PY% --version
  echo   https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)
%PY% -c "import tkinter"
if errorlevel 1 (
  echo This Python has no tkinter, which Portrait Scout's window needs.
  echo Install Python from https://www.python.org/downloads/ and keep "tcl/tk and IDLE" ticked.
  echo.
  pause
  exit /b 1
)
%PY% -c "import PIL" 2>nul
if errorlevel 1 (
  echo Pillow is not installed. Portrait Scout runs without it, but generating portraits needs it.
  echo Install it with:  %PY% -m pip install pillow
  echo.
)
%PY% portrait_scout.py %*
if errorlevel 1 (
  echo.
  echo Portrait Scout stopped with an error - see above, or temp\portrait_scout_error.txt.
  pause
)
