$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$locationPushed = $false

function Invoke-Checked {
    param([string]$Label, [scriptblock]$Command)
    Write-Host "`n$Label" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Label failed with exit code $LASTEXITCODE" }
}

function Read-EnvFile {
    param([string]$Path)
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $Path -ErrorAction Stop) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
            $value = $Matches[2].Trim()
            if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            $values[$Matches[1]] = $value
        }
    }
    return $values
}

function Get-AppContainerId {
    $ids = @(& docker compose ps -aq bankservices 2>$null)
    $composeExit = $LASTEXITCODE
    $id = $ids | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) } | Select-Object -First 1
    if (-not $id) {
        $values = Read-EnvFile (Join-Path $root '.env')
        $projectName = [string]$values['COMPOSE_PROJECT_NAME']
        if ([string]::IsNullOrWhiteSpace($projectName)) { $projectName = 'bankservices-v113' }
        $ids = @(& docker ps -aq --filter "label=com.docker.compose.project=$projectName" --filter 'label=com.docker.compose.service=bankservices' 2>$null)
        $dockerExit = $LASTEXITCODE
        $id = $ids | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) } | Select-Object -First 1
        if ($dockerExit -ne 0 -and $composeExit -ne 0) { return '' }
    }
    if (-not $id) { return '' }
    return ([string]$id).Trim()
}

function Wait-ForAppContainer {
    param([int]$TimeoutSeconds = 90)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $id = Get-AppContainerId
        if (-not [string]::IsNullOrWhiteSpace($id)) { return $id }
        Start-Sleep -Seconds 2
    }
    return ''
}

function Wait-ForAppContainerRunning {
    param([string]$ContainerId, [int]$TimeoutSeconds = 90)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $lastState = 'unknown'
    while ((Get-Date) -lt $deadline) {
        $stateOutput = & docker inspect $ContainerId --format '{{.State.Status}}' 2>$null
        if ($LASTEXITCODE -eq 0) {
            $lastState = ([string]$stateOutput).Trim()
            if ($lastState -eq 'running') { return $lastState }
            if ($lastState -in @('exited', 'dead', 'removing')) { return $lastState }
        }
        Start-Sleep -Seconds 2
    }
    return $lastState
}

function Show-AppDiagnostics {
    param([string]$Reason, [string]$ContainerId)
    Write-Host "`nAPPLICATION IS NOT READY: $Reason" -ForegroundColor Red
    if ($ContainerId) {
        docker inspect $ContainerId --format 'Container state: {{.State.Status}} (exit={{.State.ExitCode}})'
    }
    docker compose ps -a
    docker compose logs --tail=160 bankservices postgres
}

try {
    Push-Location $root
    $locationPushed = $true
    if (-not (Test-Path -LiteralPath '.env')) { throw '.env is missing. Run run_windows.bat first.' }
    if (-not (Test-Path -LiteralPath 'compose.yaml')) { throw 'compose.yaml is missing. Extract the complete project ZIP.' }

    Invoke-Checked 'Checking Docker Desktop engine' { docker info --format '{{.ServerVersion}}' }
    Invoke-Checked 'Validating Docker Compose configuration' { docker compose config --quiet }

    Write-Host "`nWaiting for the BankServices container to become discoverable..." -ForegroundColor Cyan
    $appContainer = Wait-ForAppContainer -TimeoutSeconds 90
    if ([string]::IsNullOrWhiteSpace([string]$appContainer)) {
        docker compose ps -a
        docker ps -a --filter 'label=com.docker.compose.service=bankservices'
        throw 'No BankServices container appeared in Compose or Docker label discovery within 90 seconds. Start the application first with run_windows.bat.'
    }
    $appContainer = ([string]$appContainer).Trim()
    Write-Host 'Waiting for the application container process to enter the running state...' -ForegroundColor Cyan
    $state = Wait-ForAppContainerRunning -ContainerId $appContainer -TimeoutSeconds 90
    if ($state -ne 'running') {
        Show-AppDiagnostics -Reason "The application container did not reach running state within 90 seconds (last state: $state). Start/fix it with run_windows.bat before loading demo data." -ContainerId $appContainer
        throw 'BankServices is stopped. Demo data was not loaded.'
    }

    $values = Read-EnvFile (Join-Path $root '.env')
    $port = if ($values.ContainsKey('BANKSERVICES_HOST_PORT')) { $values['BANKSERVICES_HOST_PORT'] } else { '8000' }
    $bind = if ($values.ContainsKey('BANKSERVICES_BIND_ADDRESS')) { $values['BANKSERVICES_BIND_ADDRESS'] } else { '127.0.0.1' }
    $browserHost = if ([string]::IsNullOrWhiteSpace($bind) -or $bind -eq '0.0.0.0') { '127.0.0.1' } else { $bind }
    $healthUrl = "http://${browserHost}:${port}/api/health/ready"

    Write-Host "`nChecking API readiness before inserting demo records..." -ForegroundColor Cyan
    $ready = $false
    $deadline = (Get-Date).AddSeconds(900)
    $lastError = 'The API has not returned READY yet.'
    while ((Get-Date) -lt $deadline) {
        $state = (& docker inspect $appContainer --format '{{.State.Status}}')
        if ($LASTEXITCODE -ne 0 -or ([string]$state).Trim() -ne 'running') {
            Show-AppDiagnostics -Reason "The application stopped while waiting for readiness (state: $state)." -ContainerId $appContainer
            throw 'BankServices stopped. Demo data was not loaded.'
        }
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 5
            if ($health.status -eq 'READY') { $ready = $true; break }
            $lastError = "Unexpected readiness response: $($health | ConvertTo-Json -Compress)"
        } catch { $lastError = $_.Exception.Message }
        Start-Sleep -Seconds 3
    }
    if (-not $ready) {
        Show-AppDiagnostics -Reason "The API did not become READY. $lastError" -ContainerId $appContainer
        throw 'API readiness check failed after 15 minutes. Demo data was not loaded.'
    }

    # Demo credentials are prepared only after the user explicitly runs this
    # loader and the API is READY. This helper reuses .env/DEMO_LOGIN.txt first
    # and generates a password only when no prior demo credential exists.
    Invoke-Checked 'Preparing or recovering local demo credentials' {
        python scripts/prepare_demo_credentials.py
    }

    $values = Read-EnvFile (Join-Path $root '.env')
    $demoPassword = [string]$values['BANK_DEMO_PASSWORD']
    if ([string]::IsNullOrWhiteSpace($demoPassword) -or $demoPassword.Length -lt 16) {
        throw 'A valid BANK_DEMO_PASSWORD is missing from the bundled .env. No database changes were made.'
    }
    $demoLoginPath = Join-Path $root 'DEMO_LOGIN.txt'
    $demoNote = @"
BankServices local demo credentials
===================================

Demo accounts are created only by run_demo_data.bat after the application is READY.
Usernames: demo_manager, demo_teller, demo_manager_alger, demo_teller_alger, demo_manager_oran, demo_teller_oran, demo_manager_tiaret, demo_teller_tiaret, demo_customer through demo_customer20
Password: $demoPassword

Change demo passwords before allowing LAN access. Do not publish this file.
"@
    [System.IO.File]::WriteAllText($demoLoginPath, $demoNote, [System.Text.UTF8Encoding]::new($false))
    Write-Host 'Bundled demo password validated; credential note is ready locally.' -ForegroundColor Green

    # Pass the secret only to this one-shot process; never print it or persist it in the service environment.
    $env:BANK_DEMO_PASSWORD = $demoPassword
    $demoPassword = $null
    try {
        Invoke-Checked 'Inserting demo records transactionally (only on an eligible empty business database)' {
            docker compose exec -T -e BANK_DEMO_PASSWORD bankservices python scripts/load_demo_data.py --apply
        }
    }
    finally {
        Remove-Item Env:\BANK_DEMO_PASSWORD -ErrorAction SilentlyContinue
    }

    Write-Host "`nDemo credentials file: $(Join-Path $root 'DEMO_LOGIN.txt')" -ForegroundColor Yellow
    Write-Host 'Demo loader does not reset existing users or passwords. A database with existing business records is skipped.' -ForegroundColor Green
}
catch {
    Write-Host "`nDEMO DATA FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Diagnostics:' -ForegroundColor Yellow
    Write-Host '  docker compose ps -a'
    Write-Host '  docker compose logs --tail=120 bankservices postgres'
    Write-Host 'No database volume is deleted by this script.' -ForegroundColor Yellow
    if ($locationPushed) { Pop-Location; $locationPushed = $false }
    exit 1
}
finally {
    if ($locationPushed) { Pop-Location }
}
