@echo off
setlocal
cd /d "%~dp0.."
if not exist "logs" mkdir "logs"
set "LOG_FILE=logs\scheduled_backup.log"
echo [%date% %time%] BankServices scheduled backup starting >> "%LOG_FILE%"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "scripts\scheduled_backup.py" >> "%LOG_FILE%" 2>&1
) else (
  py -3 "scripts\scheduled_backup.py" >> "%LOG_FILE%" 2>&1
)
if errorlevel 1 (
  echo [%date% %time%] BankServices backup FAILED. >> "%LOG_FILE%"
  echo BankServices backup FAILED. See logs\scheduled_backup.log
  exit /b 1
)
echo [%date% %time%] BankServices local backup completed successfully. >> "%LOG_FILE%"

rem Replicate only when an off-site path is explicitly configured in .env.
set "OFFSITE_CONFIGURED="
if exist ".env" (
  for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if "%%A"=="BANK_BACKUP_OFFSITE_DIR" if not "%%B"=="" set "OFFSITE_CONFIGURED=1"
  )
)
if defined OFFSITE_CONFIGURED (
  echo [%date% %time%] BankServices off-site replication starting. >> "%LOG_FILE%"
  if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "scripts\replicate_backups.py" >> "%LOG_FILE%" 2>&1
  ) else (
    py -3 "scripts\replicate_backups.py" >> "%LOG_FILE%" 2>&1
  )
  if errorlevel 1 (
    echo [%date% %time%] BankServices off-site replication FAILED. Local archive preserved. >> "%LOG_FILE%"
    echo BankServices off-site replication FAILED. See logs\scheduled_backup.log
    exit /b 2
  )
  echo [%date% %time%] BankServices off-site replication completed. >> "%LOG_FILE%"
)
endlocal
