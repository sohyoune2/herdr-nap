@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
where python >nul 2>nul || (echo Python 3.11+ is required. & pause & exit /b 1)
python "%~dp0install.py"
if errorlevel 1 (pause & exit /b 1)
pause
