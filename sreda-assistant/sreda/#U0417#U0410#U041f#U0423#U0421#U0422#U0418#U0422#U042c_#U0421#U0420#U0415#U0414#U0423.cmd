@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Sreda

rem 1) Python iz .venv (tuda install.py stavit zavisimosti)
set "PY=%~dp0.venv\Scripts\python.exe"
if exist "%PY%" goto run

rem 2) fallback: sistemnyy python
where python >nul 2>nul
if %errorlevel%==0 (
  set "PY=python"
  goto run
)

echo [!] Python ne nayden. Snachala zapusti USTANOVIT_SREDU.cmd
pause
exit /b 1

:run
echo Zapusk Sredy cherez: %PY%
echo Brauzer: http://localhost:5000
echo (Esli upadet - oshibka budet vidna nizhe, prishli ee mne)
echo.
"%PY%" app.py
echo.
echo === Sreda ostanovlena ===
pause
