@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo.
echo ==========================================================
echo          SEREVA BANK 1.0.0 - Explicit Demo Data Loader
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
  echo Docker Desktop is required. Start Docker Desktop and run run_windows.bat first.
  pause
  exit /b 1
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run_demo_data_windows.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Demo data was not loaded. Review the error above.
  pause
) else (
  echo.
  echo Demo data command completed. Review the status shown above.
  pause
)
endlocal & exit /b %RC%
