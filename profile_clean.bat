@echo off
chcp 65001 >nul
setlocal

REM ===== 対象プロファイル一覧 =====
set "P0=C:\naishoku_edge_profile"
set "P1=C:\naishoku_edge_profile_w1"
set "P2=C:\naishoku_edge_profile_w2"
set "P3=C:\naishoku_edge_profile_w3"
set "P4=C:\naishoku_edge_profile_w4"

echo ==========================================
echo [1] Kill Edge processes (safety)
echo ==========================================
REM ※自動化用。手動Edgeも落ちます
taskkill /F /IM msedge.exe >nul 2>&1
taskkill /F /IM msedgewebview2.exe >nul 2>&1

echo.
echo ==========================================
echo [2] Clean profile Sessions
echo ==========================================

call :CLEAN_ONE "%P0%"
call :CLEAN_ONE "%P1%"
call :CLEAN_ONE "%P2%"
call :CLEAN_ONE "%P3%"
call :CLEAN_ONE "%P4%"

echo.
echo [OK] done.
pause
goto :eof

:CLEAN_ONE
set "PDIR=%~1"
if not exist "%PDIR%" (
  echo [SKIP] not found: %PDIR%
  goto :eof
)

REM Default が無いケースもあるので両方見る
for %%D in ("Default" "Profile 1" "Profile 2") do (
  if exist "%PDIR%\%%~D\Sessions" (
    echo - delete: %PDIR%\%%~D\Sessions
    rmdir /S /Q "%PDIR%\%%~D\Sessions" >nul 2>&1
  )
  REM Session Storage は重いので、必要になったらONにする
  REM if exist "%PDIR%\%%~D\Session Storage" (
  REM   echo - delete: %PDIR%\%%~D\Session Storage
  REM   rmdir /S /Q "%PDIR%\%%~D\Session Storage" >nul 2>&1
  REM )
)

goto :eof
