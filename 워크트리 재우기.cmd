@echo off
chcp 65001 >nul
set PYTHONUTF8=1
if "%~1"=="" (
    start "" pythonw "%~dp0herdr_nap.py" open-menu
    exit /b
)
python "%~dp0herdr_nap.py" %*
