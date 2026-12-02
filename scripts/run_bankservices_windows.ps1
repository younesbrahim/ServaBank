param(
    [int]$PostgresTimeoutSeconds = 120,
    [int]$ApplicationTimeoutSeconds = 900
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
$locationPushed = $true

function Invoke-Checked {
    param([string]$Label, [scriptblock]$Command)
    Write-Host "`n$Label" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

function Read-EnvFile {
    param([string]$Path)
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $Path -ErrorAction Stop) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
            $key = $Matches[1]
            $value = $Matches[2].Trim()
            if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            $values[$key] = $value
        }
    }
    return $values
}

function Get-ComposeContainerId {
    param([string]$Service)

    # Compose may briefly return an empty listing immediately after `up -d` even
    # though Docker has already created the container. Query Compose first, then
    # fall back to Docker's stable Compose labels (including non-running states).
    $ids = @(& docker compose ps -aq $Service 2>$null)
    $composeExit = $LASTEXITCODE
    $id = $ids | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) } | Select-Object -First 1
    if (-not $id) {
        $configuration = Read-EnvFile (Join-Path $root '.env')
        $projectName = [string]$configuration['COMPOSE_PROJECT_NAME']
        if ([string]::IsNullOrWhiteSpace($projectName)) { $projectName = 'bankservices-v113' }
        $ids = @(& docker ps -aq --filter "label=com.docker.compose.project=$projectName" --filter "label=com.docker.compose.service=$Service" 2>$null)
        $dockerExit = $LASTEXITCODE
        $id = $ids | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) } | Select-Object -First 1
        if ($dockerExit -ne 0 -and $composeExit -ne 0) { return '' }
    }
    if (-not $id) { return '' }
    return ([string]$id).Trim()
}

function Wait-ForComposeContainer {
    param([string]$Service, [int]$TimeoutSeconds = 90)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $id = Get-ComposeContainerId -Service $Service
        if (-not [string]::IsNullOrWhiteSpace($id)) { return $id }
        Start-Sleep -Seconds 2
    }
    return ''
}

function Wait-ForContainerRunning {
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

function Stop-WithAppDiagnostics {
    param([string]$Reason, [string]$ContainerId)
    Write-Host "`nAPPLICATION CONTAINER DIAGNOSTICS: $Reason" -ForegroundColor Red
    if ($ContainerId) {
        $state = (& docker inspect $ContainerId --format '{{.State.Status}} (exit={{.State.ExitCode}})')
        Write-Host "Container state: $state" -ForegroundColor Yellow
    }
    docker compose ps -a
    docker compose logs --tail=200 bankservices postgres
    throw $Reason
}

function Ensure-DockerDesktopEngine {
    Write-Host "`nChecking Docker Desktop Linux Engine" -ForegroundColor Cyan
    $versionOutput = & docker info --format '{{.ServerVersion}}' 2>$null
    $dockerExit = $LASTEXITCODE
    if ($dockerExit -eq 0 -and -not [string]::IsNullOrWhiteSpace(($versionOutput | Out-String).Trim())) {
        $osType = & docker info --format '{{.OSType}}' 2>$null
        if ($LASTEXITCODE -ne 0 -or ($osType | Out-String).Trim() -ne 'linux') {
            throw 'Docker Engine is running in Windows-container mode. Switch Docker Desktop to Linux containers (WSL2) and run run_windows.bat again.'
        }
        Write-Host "Docker Linux Engine is ready: $(($versionOutput | Out-String).Trim())" -ForegroundColor Green
        return
    }

    $candidatePaths = @()
    if ($env:ProgramFiles) { $candidatePaths += (Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe') }
    if ($env:ProgramW6432) { $candidatePaths += (Join-Path $env:ProgramW6432 'Docker\Docker\Docker Desktop.exe') }
    if ($env:LOCALAPPDATA) {
        $candidatePaths += (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop.exe')
        $candidatePaths += (Join-Path $env:LOCALAPPDATA 'Programs\Docker\Docker Desktop.exe')
    }
    $candidates = $candidatePaths | Where-Object { Test-Path -LiteralPath $_ }
    $desktopExe = $candidates | Select-Object -First 1
    if (-not $desktopExe) {
        throw 'Docker Engine is unavailable and Docker Desktop.exe was not found. Install Docker Desktop for Windows, open it, switch to Linux containers, and run this launcher again.'
    }

    $desktopProcess = Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $desktopProcess) {
        Write-Host 'Docker Desktop is installed but not running. Starting it now...' -ForegroundColor Yellow
        Start-Process -FilePath $desktopExe | Out-Null
    } else {
        Write-Host 'Docker Desktop is open; waiting for its Linux Engine...' -ForegroundColor Yellow
    }

    $deadline = (Get-Date).AddSeconds(300)
    $lastVersion = ''
    while ((Get-Date) -lt $deadline) {
        $versionOutput = & docker info --format '{{.ServerVersion}}' 2>$null
        $dockerExit = $LASTEXITCODE
        if ($dockerExit -eq 0 -and -not [string]::IsNullOrWhiteSpace(($versionOutput | Out-String).Trim())) {
            $osType = & docker info --format '{{.OSType}}' 2>$null
            if ($LASTEXITCODE -ne 0 -or ($osType | Out-String).Trim() -ne 'linux') {
                throw 'Docker Engine is running in Windows-container mode. Switch Docker Desktop to Linux containers (WSL2) and run run_windows.bat again.'
            }
            $lastVersion = ($versionOutput | Out-String).Trim()
            Write-Host "Docker Linux Engine is ready: $lastVersion" -ForegroundColor Green
            return
        }
        Start-Sleep -Seconds 4
    }
    throw 'Docker Desktop was started, but its Linux Engine did not become available within 5 minutes. Open Docker Desktop, wait until it says Engine running, ensure Linux containers are selected, then run run_windows.bat again.'
}

function Ensure-DatabasePreserved {
    param([string]$DatabasePassword)

    if ($DatabasePassword -notmatch '^[A-Za-z0-9_-]{20,}$') {
        throw 'POSTGRES_PASSWORD in .env is missing or invalid; database credentials were not changed.'
    }

    # Upgrade-safe policy: never DROP DATABASE, recreate the database, or remove
    # its Docker volume from the normal launcher. Existing tables are preserved.
    $databaseExistsOutput = & docker compose exec -T postgres psql -X -A -t -U bankservices -d postgres -c "SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname='bankservices');"
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the bankservices database.' }
    $databaseExists = (($databaseExistsOutput | Out-String).Trim() -eq 't')
    if (-not $databaseExists) {
        Invoke-Checked 'Creating the missing empty bankservices database' {
            docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U bankservices -d postgres -c "CREATE DATABASE bankservices OWNER bankservices;"
        }
    }

    $tableOutput = & docker compose exec -T postgres psql -X -A -t -U bankservices -d bankservices -c "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema') AND table_type='BASE TABLE';"
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect existing bankservices tables.' }
    $tableText = (($tableOutput | Out-String).Trim())
    if ($tableText -notmatch '^\d+$') { throw 'Could not determine the existing application table count; database was left untouched.' }
    $tableCount = [int]$tableText

    Write-Host "`nUPGRADE-SAFE DATABASE CHECK" -ForegroundColor Cyan
    Write-Host 'Normal startup never drops or recreates the bankservices database.' -ForegroundColor Green
    Write-Host "Existing application tables: $tableCount | PostgreSQL volume: preserved" -ForegroundColor Yellow
    if ($tableCount -gt 0) {
        Write-Host 'Existing bank data detected. All existing tables, accounts, transactions and users will be preserved; additive migrations will run on startup.' -ForegroundColor Green
    } else {
        Write-Host 'The application database is empty. It will be initialized by the application on first startup.' -ForegroundColor Green
    }

    Write-Host "`nSynchronizing PostgreSQL login with the local .env configuration" -ForegroundColor Cyan
    $alterRoleSql = "ALTER ROLE bankservices WITH PASSWORD '$DatabasePassword';"
    $alterRoleSql | docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U bankservices -d postgres
    if ($LASTEXITCODE -ne 0) { throw 'Could not synchronize the PostgreSQL role password. Existing database was preserved.' }

}

function Set-EnvFileValue {
    param([string]$Path, [string]$Name, [string]$Value)
    $content = @()
    if (Test-Path -LiteralPath $Path) { $content = @(Get-Content -LiteralPath $Path) }
    $pattern = '^\s*#?\s*' + [regex]::Escape($Name) + '\s*='
    $found = $false
    $updated = foreach ($line in $content) {
        if ($line -match $pattern) {
            $found = $true
            "$Name=$Value"
        } else {
            $line
        }
    }
    if (-not $found) { $updated += "$Name=$Value" }
    $text = ($updated -join "`r`n") + "`r`n"
    [System.IO.File]::WriteAllText($Path, $text, [System.Text.UTF8Encoding]::new($false))
}

function Test-LocalTcpPortAvailable {
    param([int]$Port)
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) { $listener.Stop() }
    }
}

function Test-PortPublishedByComposeProject {
    param([int]$Port, [string]$ProjectName)
    $output = @(& docker ps --filter "label=com.docker.compose.project=$ProjectName" --format '{{.Ports}}' 2>$null)
    if ($LASTEXITCODE -ne 0) { return $false }
    $pattern = '(?:127\.0\.0\.1:|0\.0\.0\.0:|\[::\]:|:::)?' + [regex]::Escape([string]$Port) + '->'
    foreach ($line in $output) {
        if ([regex]::IsMatch([string]$line, $pattern)) { return $true }
    }
    return $false
}

function Select-LocalPublishPort {
    param([string]$RawPort, [string]$SettingName, [int]$DefaultPort, [string]$ProjectName)
    $preferred = $DefaultPort
    if (-not [string]::IsNullOrWhiteSpace($RawPort)) {
        $parsed = 0
        if (-not [int]::TryParse($RawPort, [ref]$parsed)) { throw "$SettingName in .env must be a valid TCP port." }
        $preferred = $parsed
    }
    if ($preferred -lt 1024 -or $preferred -gt 65535) { throw "$SettingName must be between 1024 and 65535." }
    if ((Test-LocalTcpPortAvailable -Port $preferred) -or (Test-PortPublishedByComposeProject -Port $preferred -ProjectName $ProjectName)) {
        return $preferred
    }
    for ($candidate = $preferred + 1; $candidate -le [Math]::Min($preferred + 100, 65535); $candidate++) {
        if (Test-LocalTcpPortAvailable -Port $candidate) {
            Write-Host "$SettingName port $preferred is occupied; selected $candidate instead." -ForegroundColor Yellow
            return $candidate
        }
    }
    throw "No free TCP port found near $preferred for $SettingName."
}

function Prepare-BundledConfiguration {
    $envPath = Join-Path $root '.env'
    if (-not (Test-Path -LiteralPath $envPath)) {
        Write-Host 'No local .env found. Preparing first-run secrets from .env.example without touching existing Docker volumes.' -ForegroundColor Yellow
        python scripts\setup_windows_env.py --mode postgres
        if ($LASTEXITCODE -ne 0) { throw 'First-run configuration failed. Existing databases and Docker volumes were not modified.' }
    }
    $values = Read-EnvFile $envPath
    $appSecret = [string]$values['BANKSERVICES_SECRET']
    $pgPassword = [string]$values['POSTGRES_PASSWORD']
    $adminUser = [string]$values['BANK_BOOTSTRAP_ADMIN_USERNAME']
    $adminPassword = [string]$values['BANK_BOOTSTRAP_ADMIN_PASSWORD']
    $demoPassword = [string]$values['BANK_DEMO_PASSWORD']
    $backupKey = [string]$values['BANK_BACKUP_ENCRYPTION_KEY']
    if ($appSecret.Length -lt 32 -or $appSecret -match '(?i)change_this|replace-with|your_secret') { throw 'BANKSERVICES_SECRET is missing, too short or a placeholder.' }
    if ($pgPassword -notmatch '^[A-Za-z0-9_-]{20,}$') { throw 'Bundled POSTGRES_PASSWORD is missing or invalid.' }
    if ([string]::IsNullOrWhiteSpace($adminUser) -or $adminPassword.Length -lt 16) { throw 'First-admin credentials are missing or invalid in the local .env.' }
    if ($values['BANK_ALLOW_DEMO_USERS'] -eq 'true' -and $demoPassword.Length -lt 16) { throw 'BANK_DEMO_PASSWORD is invalid while demo users are enabled.' }
    if ($backupKey -notmatch '^[A-Za-z0-9_-]{43}$') { throw 'BANK_BACKUP_ENCRYPTION_KEY is missing or invalid in the local .env.' }

    $firstLoginPath = Join-Path $root 'FIRST_LOGIN.txt'
    if (Test-Path -LiteralPath $firstLoginPath) {
        $firstLogin = Get-Content -LiteralPath $firstLoginPath -Raw
        if ($firstLogin -notmatch ('(?m)^Username:\s*' + [regex]::Escape($adminUser) + '\s*$') -or
            $firstLogin -notmatch ('(?m)^Password:\s*' + [regex]::Escape($adminPassword) + '\s*$')) {
            throw 'FIRST_LOGIN.txt does not match the local .env administrator credentials. Keep the original local credentials.'
        }
    }

    $projectName = [string]$values['COMPOSE_PROJECT_NAME']
    if ([string]::IsNullOrWhiteSpace($projectName)) { throw 'COMPOSE_PROJECT_NAME is missing from the bundled .env.' }
    $postgresPort = Select-LocalPublishPort -RawPort ([string]$values['POSTGRES_HOST_PORT']) -SettingName 'POSTGRES_HOST_PORT' -DefaultPort 5432 -ProjectName $projectName
    $appPort = Select-LocalPublishPort -RawPort ([string]$values['BANKSERVICES_HOST_PORT']) -SettingName 'BANKSERVICES_HOST_PORT' -DefaultPort 8000 -ProjectName $projectName

    Set-EnvFileValue -Path $envPath -Name 'POSTGRES_HOST_PORT' -Value ([string]$postgresPort)
    Set-EnvFileValue -Path $envPath -Name 'BANKSERVICES_HOST_PORT' -Value ([string]$appPort)
    Set-EnvFileValue -Path $envPath -Name 'POSTGRES_HOST_PORT_LOCKED' -Value 'true'
    Set-EnvFileValue -Path $envPath -Name 'BANKSERVICES_HOST_PORT_LOCKED' -Value 'true'
    Set-EnvFileValue -Path $envPath -Name 'DATABASE_URL' -Value "postgresql://bankservices:$pgPassword@127.0.0.1:$postgresPort/bankservices"
    Set-EnvFileValue -Path $envPath -Name 'BANK_LOAD_DEMO_DATA' -Value 'false'

    Write-Host 'Loaded the local .env; existing secrets and database credentials were preserved.' -ForegroundColor Green
    Write-Host 'Local secrets remain outside the release ZIP; this launcher will not rotate valid existing secrets.' -ForegroundColor Green
    Write-Host "Compose project: $projectName | PostgreSQL port: $postgresPort | Application port: $appPort" -ForegroundColor Cyan
    Write-Host 'Customer email PIN is optional and remains disabled until owner-issued SMTP credentials are added.' -ForegroundColor Yellow
}

try {
    if (-not (Test-Path -LiteralPath (Join-Path $root 'compose.yaml'))) { throw 'compose.yaml is missing; extract the complete BankServices ZIP first.' }
    Ensure-DockerDesktopEngine
    Write-Host "`nValidating bundled .env and preparing one-click configuration" -ForegroundColor Cyan
    Prepare-BundledConfiguration
    Invoke-Checked 'Validating Docker Compose configuration' { docker compose config --quiet }

    $previousAppContainer = Get-ComposeContainerId -Service 'bankservices'
    if ($previousAppContainer) {
        Invoke-Checked 'Stopping any previous BankServices backend before the database safety checks' { docker compose stop bankservices }
    }
    Invoke-Checked 'Downloading the PostgreSQL image (skipped automatically if already present)' { docker compose pull postgres }
    Invoke-Checked 'Starting PostgreSQL database' { docker compose up -d postgres }
    $deadline = (Get-Date).AddSeconds($PostgresTimeoutSeconds)
    $postgresReady = $false
    while ((Get-Date) -lt $deadline) {
        docker compose exec -T postgres pg_isready -U bankservices -d bankservices *> $null
        if ($LASTEXITCODE -eq 0) { $postgresReady = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $postgresReady) { throw "PostgreSQL did not become ready within $PostgresTimeoutSeconds seconds." }

    # Build the immutable application image before backup validation so the pinned
    # Python runtime and cryptography dependency are available inside Docker. This
    # changes no database state; the safety backup still precedes any DB role update.
    Invoke-Checked 'Building FastAPI + React and downloading missing Node/Python base images' { docker compose build --pull bankservices }

    # Take the safety backup before changing the DB role password. Crypto checks and
    # encryption run inside the built image, never with an unprepared host Python.
    Invoke-Checked 'Verifying pre-upgrade backup safety' { powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File scripts\pre_upgrade_backup.ps1 }

    # Upgrade-safe database check: preserve the existing project/database and let
    # the application apply additive schema migrations after the image is rebuilt.
    $envValues = Read-EnvFile (Join-Path $root '.env')
    $dbPassword = [string]$envValues['POSTGRES_PASSWORD']
    Ensure-DatabasePreserved -DatabasePassword $dbPassword
    Invoke-Checked 'Testing PostgreSQL TCP authentication used by FastAPI' {
        docker compose exec -T postgres sh -lc 'PGPASSWORD="$POSTGRES_PASSWORD" psql -X -w -h 127.0.0.1 -U bankservices -d bankservices -c "SELECT 1;"'
    }
    $dbPassword = $null
    $envValues = $null

    Invoke-Checked 'Starting FastAPI + React application' { docker compose up -d bankservices }
    Write-Host 'Waiting for Docker to publish the new application container in its Compose listing...' -ForegroundColor Cyan
    $containerId = Wait-ForComposeContainer -Service 'bankservices' -TimeoutSeconds 90
    if (-not $containerId) {
        docker compose ps -a
        docker ps -a --filter 'label=com.docker.compose.service=bankservices'
        Stop-WithAppDiagnostics -Reason 'The BankServices container did not appear in Docker Compose or Docker label discovery within 90 seconds.' -ContainerId ''
    }

    Write-Host 'Waiting for the application container process to enter the running state...' -ForegroundColor Cyan
    $initialContainerState = Wait-ForContainerRunning -ContainerId $containerId -TimeoutSeconds 90
    if ($initialContainerState -ne 'running') {
        Stop-WithAppDiagnostics -Reason "The BankServices container did not reach running state within 90 seconds (last state: $initialContainerState)." -ContainerId $containerId
    }

    $envValues = Read-EnvFile (Join-Path $root '.env')
    $appPort = if ($envValues.ContainsKey('BANKSERVICES_HOST_PORT')) { $envValues['BANKSERVICES_HOST_PORT'] } else { '8000' }
    $bindAddress = if ($envValues.ContainsKey('BANKSERVICES_BIND_ADDRESS')) { $envValues['BANKSERVICES_BIND_ADDRESS'] } else { '127.0.0.1' }
    $browserHost = if ([string]::IsNullOrWhiteSpace($bindAddress) -or $bindAddress -eq '0.0.0.0') { '127.0.0.1' } else { $bindAddress }
    $appUrl = "http://${browserHost}:${appPort}"
    $healthUrl = "$appUrl/api/health/ready"

    Write-Host "`nWaiting for schema migrations, first-admin setup and API readiness..." -ForegroundColor Cyan
    $appDeadline = (Get-Date).AddSeconds($ApplicationTimeoutSeconds)
    $appReady = $false
    $lastError = 'The API has not returned READY yet.'
    while ((Get-Date) -lt $appDeadline) {
        $state = (& docker inspect $containerId --format '{{.State.Status}}')
        if ($LASTEXITCODE -ne 0) {
            Stop-WithAppDiagnostics -Reason 'Could not inspect the BankServices container state.' -ContainerId $containerId
        }
        $state = ([string]$state).Trim()
        if ($state -ne 'running') {
            Stop-WithAppDiagnostics -Reason "BankServices container stopped during startup (state: $state)." -ContainerId $containerId
        }
        try {
            $response = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 5
            if ($response.StatusCode -eq 200 -and $response.Content -match '"status"\s*:\s*"READY"') {
                $appReady = $true
                break
            }
        } catch {
            $lastError = $_.Exception.Message
        }
        Start-Sleep -Seconds 3
    }
    if (-not $appReady) {
        Stop-WithAppDiagnostics -Reason "BankServices did not become ready within $ApplicationTimeoutSeconds seconds. $lastError" -ContainerId $containerId
    }

    # Confirm React SPA is served, not only that the health endpoint responds.
    $homeResponse = Invoke-WebRequest -Uri $appUrl -UseBasicParsing -TimeoutSec 10
    if ($homeResponse.StatusCode -ne 200 -or $homeResponse.Content -notmatch 'id="root"') {
        Stop-WithAppDiagnostics -Reason 'The API is ready but the React application index was not served correctly.' -ContainerId $containerId
    }

    Write-Host "`nBankServices is READY: $appUrl" -ForegroundColor Green
    Write-Host 'Database: PostgreSQL 16.16 (persistent Docker volume)' -ForegroundColor Green
    Write-Host 'Demo data: not loaded automatically. Run run_demo_data.bat separately when needed.' -ForegroundColor Green
    if (Test-Path -LiteralPath (Join-Path $root 'FIRST_LOGIN.txt')) { Write-Host "Administrator credentials: $(Join-Path $root 'FIRST_LOGIN.txt')" -ForegroundColor Yellow }
    Write-Host 'Opening the application in your default browser...' -ForegroundColor Cyan
    Start-Process $appUrl
    Write-Host 'Keep Docker Desktop running. Stop services with: docker compose stop bankservices postgres'
    $locationPushed = $false
    Pop-Location
}
catch {
    Write-Host "`nSTARTUP FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Diagnostic commands:' -ForegroundColor Yellow
    Write-Host '  docker compose ps -a'
    Write-Host '  docker compose logs --tail=180 bankservices postgres'
    Write-Host 'Do not run docker compose down -v and do not delete the PostgreSQL volume.' -ForegroundColor Yellow
    Write-Host 'If Docker Desktop is installed but unavailable, open it and wait for Linux Engine running.' -ForegroundColor Yellow
    if ($locationPushed) { Pop-Location; $locationPushed = $false }
    exit 1
}
finally {
    if ($locationPushed) { Pop-Location }
}
