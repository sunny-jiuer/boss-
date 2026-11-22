@echo off
chcp 65001 >nul
rem GUI entry: double-click to open the local web console
cd /d "%~dp0"

rem Clear inherited vars that can break the venv interpreter
set "PYTHONHOME="
set "PYTHONPATH="

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] venv python not found: %PY%
    echo Rebuild the venv:
    echo     uv venv .venv --python 3.13
    echo     uv pip install -r requirements.txt
    pause
    exit /b 1
)

"%PY%" "gui\server.py"
if not "%ERRORLEVEL%"=="0" pause