@echo off
chcp 65001 >nul
setlocal

REM ===============================
REM パス設定（あなたの環境）
REM ===============================

set BASE_DIR=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\thumb
set VENV_DIR=C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\venv_scrape

REM ===============================
REM venv_scrape 有効化
REM ===============================

call "%VENV_DIR%\Scripts\activate.bat"

REM ===============================
REM thumb フォルダへ移動
REM ===============================

cd /d "%BASE_DIR%"

echo.
echo ==========================================
echo cp40_master 開始
echo ==========================================
echo.

python cp40_master.py

echo.
echo ==========================================
echo 処理終了
echo ==========================================
echo.

pause
endlocal