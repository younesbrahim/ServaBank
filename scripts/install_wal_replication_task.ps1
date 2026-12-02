param(
    [string]$TaskName = "BankServices-WAL-Offsite-Replication"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Runner = Join-Path $ProjectRoot "scripts\run_wal_replication.bat"

if (-not (Test-Path -LiteralPath $Runner -PathType Leaf)) {
    throw "WAL replication runner not found: $Runner"
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot ".env") -PathType Leaf)) {
    throw "Create and configure .env before installing the WAL replication task."
}
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    throw "Task '$TaskName' already exists. Review it manually; this installer will not replace it."
}

# The current interactive Windows user runs the task. This avoids storing a
# password in the project. UNC access requires this same user to have share ACLs.
$UserId = if ($env:USERDOMAIN) { "$env:USERDOMAIN\$env:USERNAME" } else { $env:USERNAME }
$Action = New-ScheduledTaskAction -Execute $env:ComSpec -Argument "/c `"$Runner`"" -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$Principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Description "Copies completed PostgreSQL WAL archive files to the configured off-site location. Does not delete or overwrite data." | Out-Null
Write-Host "Created task '$TaskName' for $UserId. It runs every minute while this user is logged on."
Write-Host "Check logs\wal_offsite_replication.log and run the --verify-only command before treating the copy as validated."
