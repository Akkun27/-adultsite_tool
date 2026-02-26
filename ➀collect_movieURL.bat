@echo off
chcp 65001 >nul
setlocal

set "BASE=%~dp0"
if "%BASE:~-1%"=="\" set "BASE=%BASE:~0,-1%"

set "OUTDIR=%BASE%\➀collect_movieURL"
set "PY=%BASE%\venv_scrape\Scripts\python.exe"
set "SCRIPT=%BASE%\collect_movieURL.py"

if not exist "%PY%" (
  echo [ERROR] python.exe not found
  echo %PY%
  pause
  goto :end
)

if not exist "%SCRIPT%" (
  echo [ERROR] script not found
  echo %SCRIPT%
  pause
  goto :end
)

if not exist "%OUTDIR%" mkdir "%OUTDIR%"

"%PY%" "%SCRIPT%" --mode master --outdir "%OUTDIR%" --workers 4 --target-ok 50

echo.
echo ========= 完了 =========
echo Press any key to delete run_XXXX folders . . .
pause >nul

echo.
echo [CLEANUP] deleting run_* folders in:
echo %OUTDIR%
echo.

for /d %%D in ("%OUTDIR%\run_*") do (
  echo deleting %%D
  rmdir /s /q "%%D"
)

REM ★ last_run_root.txt も不要なら消す
if exist "%OUTDIR%\last_run_root.txt" del /f /q "%OUTDIR%\last_run_root.txt"

echo.
echo [OK] cleanup finished
pause

:end
endlocal
