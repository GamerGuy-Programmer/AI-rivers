@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 goto missing_python

py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))"
if errorlevel 1 goto old_python

if not exist .venv (
    py -3 -m venv .venv
    if errorlevel 1 goto failed
)

call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip >nul
python -m pip install -e . >nul
if errorlevel 1 goto failed

if not exist "%LOCALAPPDATA%\AIRivers" mkdir "%LOCALAPPDATA%\AIRivers"
if not exist "%LOCALAPPDATA%\AIRivers\tasks.json" copy /y "config\tasks.example.json" "%LOCALAPPDATA%\AIRivers\tasks.json" >nul

echo AI Rivers is ready. Starting the Windows companion...
airivers-companion
if errorlevel 1 goto failed
goto done

:missing_python
echo Python 3.11 or newer is required.
echo Install Python from https://www.python.org/downloads/ and run this file again.
pause
exit /b 1

:old_python
echo Python 3.11 or newer is required. Please update Python and run this file again.
pause
exit /b 1

:failed
echo.
echo Setup failed. Review the error above.
pause
exit /b 1

:done
endlocal
