@echo off
chcp 65001 >nul
setlocal

REM === このbatの場所（naishoku_tool）へ移動 ===
cd /d "%~dp0"

REM === venv_scrape の python.exe（naishoku_tool直下）===
set PY=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape\Scripts\python.exe

REM === 実行スクリプト ===
set SCRIPT=%~dp0wp_post_ui_classic.py

echo BAT_PATH=%~dp0
echo PY=%PY%
echo SCRIPT=%SCRIPT%
echo.

if not exist "%PY%" (
  echo [ERROR] python が見つかりません: "%PY%"
  echo venv_scrape が "C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape" にあるか確認してね。
  pause
  exit /b 1
)

if not exist "%SCRIPT%" (
  echo [ERROR] スクリプトが見つかりません: "%SCRIPT%"
  pause
  exit /b 1
)

echo [RUN] wp_post_ui_classic.py
echo.

"%PY%" "%SCRIPT%"

echo.
echo [DONE]
pause
endlocal
