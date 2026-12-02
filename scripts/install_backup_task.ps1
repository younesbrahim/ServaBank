param([string]$TaskName = 'BankServices-Daily-Backup', [string]$Time = '21:30')
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $PSScriptRoot 'run_scheduled_backup.bat'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$script`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description 'BankServices automatic backup, validation, restore drill and optional off-site replication' -Force | Out-Null
Write-Host "Scheduled task '$TaskName' registered daily at $Time."
