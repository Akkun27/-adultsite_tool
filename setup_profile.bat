@echo off
chcp 65001 >nul
setlocal

REM === この bat のある場所（naishoku_tool）へ移動 ===
cd /d "%~dp0"

REM === venv_scrape の python.exe（thumb配下ではない）===
set PY=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape\Scripts\python.exe

REM === 実行スクリプト ===
set SCRIPT=%~dp0setup_profile.py

echo BAT_PATH=%~dp0
echo PY=%PY%
echo SCRIPT=%SCRIPT%
echo.

if not exist "%PY%" (
  echo [ERROR] python が見つかりません
  pause
  exit /b 1
)

if not exist "%SCRIPT%" (
  echo [ERROR] setup_profile.py が見つかりません
  pause
  exit /b 1
)

echo [RUN] setup_profile.py
echo.

"%PY%" "%SCRIPT%"

echo.
echo [DONE]
pause
endlocal
