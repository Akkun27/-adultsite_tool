@echo off
setlocal EnableExtensions
chcp 65001 >nul

set "VENV_DIR=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape"
set "BASE_DIR=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\thumb"

if not exist "%VENV_DIR%\Scripts\activate.bat" (
  echo [ERROR] activate.bat not found
  echo %VENV_DIR%\Scripts\activate.bat
  pause
  exit /b 1
)

call "%VENV_DIR%\Scripts\activate.bat"
cd /d "%BASE_DIR%" || (echo [ERROR] cd failed & pause & exit /b 1)

python cp40_recapture_one.py

pause
endlocal