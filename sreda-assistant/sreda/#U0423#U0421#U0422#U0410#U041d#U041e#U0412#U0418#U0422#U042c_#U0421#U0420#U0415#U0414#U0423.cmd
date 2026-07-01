@echo off
chcp 65001 >nul
title Sreda - install
cd /d "%~dp0"
echo ============================================
echo   Sreda - ustanovka i proverka sistem
echo ============================================
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo [!] Python ne nayden. Postav Python 3.10+ s python.org
  echo     i obyazatelno otmet "Add Python to PATH".
  pause
  exit /b 1
)
python scripts\install.py
echo.
echo ============================================
echo   Gotovo. Okno mozhno zakryt.
echo ============================================
pause
