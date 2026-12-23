@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "PYEXE="
where python >nul 2>nul
if not errorlevel 1 set "PYEXE=python"
if "%PYEXE%"=="" (
    where py >nul 2>nul
    if not errorlevel 1 set "PYEXE=py -3"
)
if "%PYEXE%"=="" (
    echo [ERROR] Python not found in PATH. Please install Python 3.10+ and check Add to PATH.
    pause
    exit /b 1
)

%PYEXE% -X utf8 "%~dp0mp3_to_litematic.py" %*
set "EXITCODE=%ERRORLEVEL%"
pause
exit /b %EXITCODE%
