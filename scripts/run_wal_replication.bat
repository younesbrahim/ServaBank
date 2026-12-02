@echo off
setlocal
cd /d "%~dp0.."
if not exist "logs" mkdir "logs"
set "LOG_FILE=logs\wal_offsite_replication.log"
echo [%date% %time%] PostgreSQL WAL off-site replication starting. >> "%LOG_FILE%"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "scripts\replicate_wal_archive.py" >> "%LOG_FILE%" 2>&1
) else (
  py -3 "scripts\replicate_wal_archive.py" >> "%LOG_FILE%" 2>&1
)
if errorlevel 1 (
  echo [%date% %time%] PostgreSQL WAL off-site replication FAILED. >> "%LOG_FILE%"
  exit /b 1
)
echo [%date% %time%] PostgreSQL WAL off-site replication completed. >> "%LOG_FILE%"
endlocal
