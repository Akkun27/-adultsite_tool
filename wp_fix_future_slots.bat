@echo off
chcp 65001 >nul
setlocal

REM このbatが置かれているフォルダへ移動（naishoku_tool直下）
cd /d "%~dp0"

REM venv_scrape は naishoku_tool直下にある前提
set "PY=%~dp0venv_scrape\Scripts\python.exe"
set "SCRIPT=%~dp0wp_fix_future_slots.py"

echo BAT_PATH=%~dp0
echo PY=%PY%
echo SCRIPT=%SCRIPT%
echo.

if not exist "%PY%" (
  echo [ERROR] python が見つかりません: "%PY%"
  echo venv_scrape が "%~dp0venv_scrape" にあるか確認してね。
  pause
  exit /b 1
)

if not exist "%SCRIPT%" (
  echo [ERROR] スクリプトが見つかりません: "%SCRIPT%"
  pause
  exit /b 1
)

"%PY%" "%SCRIPT%"

echo.
echo [DONE]
pause
endlocal
