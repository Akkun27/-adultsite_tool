@echo off
chcp 65001 >nul
setlocal

cd /d "%~dp0"

set PY=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape\Scripts\python.exe

echo BAT_PATH=%~dp0
echo PY=%PY%
echo SCRIPT=%~dp0thumb_batch_by_pattern.py
echo.

"%PY%" "%~dp0thumb_batch_by_pattern.py"

pause
endlocal
