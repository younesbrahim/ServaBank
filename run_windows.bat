@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo.
echo ==========================================================
echo          SEREVA BANK 1.0.0 - Banking Management Simulator
echo ==========================================================
echo.

where powershell.exe >nul 2>nul
if errorlevel 1 (
  echo Windows PowerShell was not found. It is included with Windows 10/11.
  pause
  exit /b 1
)
where docker >nul 2>nul
if errorlevel 1 (
  echo Docker CLI was not found. Install Docker Desktop for Windows and ensure Docker is added to PATH.
  pause
  exit /b 1
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run_bankservices_windows.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo SEREVA BANK did not start. Review the error above and Docker logs.
  pause
) else (
  echo.
  echo SEREVA BANK is running. You may close this window.
)
endlocal & exit /b %RC%
