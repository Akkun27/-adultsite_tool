@echo off
setlocal enabledelayedexpansion

chcp 65001 >nul

REM --- このbatのある場所を基準にする ---
set "BASE=%~dp0"
cd /d "%BASE%"

REM --- venv_scrape の python を固定 ---
set "PY=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape\Scripts\python.exe"

if not exist "%PY%" (
  echo [ERROR] python が見つかりません:
  echo %PY%
  pause
  exit /b 1
)

REM --- 実行 ---
echo [RUN] admin_check_links.py
"%PY%" "%BASE%admin_check_links.py"

echo.
echo [DONE]
pause
endlocal
