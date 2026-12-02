$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root

function Invoke-ContainerBackupEncryption {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    # Run the crypto utility inside the application image, where requirements.txt
    # (including the pinned cryptography package) is already installed. Do not rely
    # on whatever Python packages happen to exist on the Windows host.
    $composeArguments = @(
        'compose', 'run', '--rm', '--no-deps', '--entrypoint', 'python',
        'bankservices', '/app/scripts/backup_encryption.py'
    ) + $Arguments
    $output = @(& docker @composeArguments 2>&1)
    $exitCode = $LASTEXITCODE
    foreach ($line in $output) { Write-Host ([string]$line) }
    if ($exitCode -ne 0) {
        $detail = ($output | ForEach-Object { [string]$_ }) -join ' '
        throw "Container backup-encryption command failed (exit $exitCode): $detail"
    }
}

try {
    $backupDir = Join-Path $root 'backups'
    $envFile = Join-Path $root '.env'
    if (Test-Path -LiteralPath $envFile) {
        $backupSetting = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^\s*BANK_BACKUP_DIR\s*=' } | Select-Object -Last 1
        if ($backupSetting) {
            $configuredPath = ($backupSetting -split '=', 2)[1].Trim().Trim('"').Trim("'")
            if ($configuredPath) {
                if ([System.IO.Path]::IsPathRooted($configuredPath)) { $backupDir = $configuredPath }
                else { $backupDir = Join-Path $root $configuredPath }
            }
        }
    }
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
    Write-Host 'Starting/ensuring PostgreSQL is running before the application upgrade...'
    docker compose up -d postgres
    if ($LASTEXITCODE -ne 0) { throw 'Could not start the PostgreSQL service.' }

    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        docker compose exec -T postgres pg_isready -U bankservices -d bankservices *> $null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) { throw 'PostgreSQL did not become ready; application upgrade was stopped.' }

    # A brand-new installation has no application relations yet. Do not create a tiny,
    # technically valid but useless dump and then misreport it as an unreadable archive.
    $schemaSql = "SELECT CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema','pg_toast')) THEN 'INITIALIZED' ELSE 'EMPTY' END;"
    $schemaOutput = & docker compose exec -T postgres psql -X -A -t -v ON_ERROR_STOP=1 -U bankservices -d bankservices -c $schemaSql 2>&1
    $schemaExitCode = $LASTEXITCODE
    $schemaLines = @($schemaOutput | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ })
    $schemaState = if ($schemaLines.Count -gt 0) { $schemaLines[-1] } else { '' }
    if ($schemaExitCode -ne 0) { throw "Could not inspect the PostgreSQL schema: $(($schemaLines -join ' '))" }
    if ($schemaState -eq 'EMPTY') {
        Write-Host 'FIRST INSTALL: PostgreSQL contains no application tables. Pre-upgrade backup is not required; the application will create its schema and first administrator at startup.' -ForegroundColor Yellow
        exit 0
    }
    if ($schemaState -ne 'INITIALIZED') { throw "Unexpected PostgreSQL schema inspection result: $schemaState" }

    # Validate encryption policy only when an application database actually needs
    # a pre-upgrade archive. This command runs in the already-built app image.
    Invoke-ContainerBackupEncryption -Arguments @('check-policy')

    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'
    $destination = Join-Path $backupDir "bankservices_preupgrade_$stamp.dump"
    $temporary = "$destination.tmp"
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'docker'
    $psi.Arguments = 'compose exec -T postgres pg_dump --format=custom --compress=6 --no-owner --no-acl -U bankservices -d bankservices'
    $psi.WorkingDirectory = $root
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $psi
    if (-not $process.Start()) { throw 'Could not start pg_dump inside the PostgreSQL container.' }
    $stderrTask = $process.StandardError.ReadToEndAsync()
    $stream = [System.IO.File]::Create($temporary)
    try { $process.StandardOutput.BaseStream.CopyTo($stream) } finally { $stream.Dispose() }
    $process.WaitForExit()
    $stderr = $stderrTask.GetAwaiter().GetResult()
    if ($process.ExitCode -ne 0) { throw "pg_dump failed: $stderr" }

    # Read only the five-byte signature; do not load a potentially large bank backup into RAM.
    $headerStream = [System.IO.File]::OpenRead($temporary)
    try {
        $headerBytes = New-Object byte[] 5
        $headerLength = $headerStream.Read($headerBytes, 0, 5)
    }
    finally { $headerStream.Dispose() }
    if ($headerLength -ne 5 -or [System.Text.Encoding]::ASCII.GetString($headerBytes) -ne 'PGDMP') {
        throw 'The pre-upgrade archive does not have a valid PostgreSQL custom-dump header.'
    }

    # pg_restore --list reads the archive as a file inside the same PostgreSQL container.
    # This avoids Windows PowerShell/docker stdin redirection problems with binary dumps.
    $containerId = (& docker compose ps -q postgres | Select-Object -First 1)
    if (-not $containerId) { throw 'Could not identify the PostgreSQL container for archive validation.' }
    $containerId = ([string]$containerId).Trim()
    $containerArchive = "/tmp/bankservices_preupgrade_$stamp.dump"
    & docker cp $temporary "$($containerId):$containerArchive" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not copy the temporary backup into PostgreSQL for validation.' }
    try {
        $verifyOutput = & docker exec $containerId pg_restore --list $containerArchive 2>&1
        $verifyExitCode = $LASTEXITCODE
        $verifyText = (($verifyOutput | ForEach-Object { [string]$_ }) -join "`n")
        if ($verifyExitCode -ne 0) { throw "pg_restore could not read the pre-upgrade archive: $verifyText" }
        $hasTableEntries = [regex]::IsMatch($verifyText, '(?m)^\d+;\s+\d+\s+\d+\s+TABLE(?: DATA)?\s+')
        if (-not $hasTableEntries) {
            throw 'The archive is readable but contains no table entries, although the application schema was detected. Backup verification failed; the upgrade was stopped.'
        }
    }
    finally {
        & docker exec $containerId rm -f $containerArchive *> $null
    }

    Move-Item -LiteralPath $temporary -Destination $destination
    $encryptionSetting = $false
    if (Test-Path -LiteralPath $envFile) {
        $encryptionLine = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^\s*BANK_BACKUP_ENCRYPTION_ENABLED\s*=' } | Select-Object -Last 1
        if ($encryptionLine) {
            $encryptionValue = ($encryptionLine -split '=', 2)[1].Trim().Trim('"').Trim("'")
            $encryptionSetting = $encryptionValue -match '^(1|true|yes|on)$'
        }
    }
    $encryptionStatus = 'NOT_ENCRYPTED'
    $encryptionMetadata = @{ status = $encryptionStatus }
    if ($encryptionSetting) {
        $encryptedDestination = "$destination.enc"
        $containerSource = "/app/backups/$(Split-Path -Leaf $destination)"
        $containerEncryptedDestination = "/app/backups/$(Split-Path -Leaf $encryptedDestination)"
        Invoke-ContainerBackupEncryption -Arguments @('encrypt', $containerSource, $containerEncryptedDestination)
        Invoke-ContainerBackupEncryption -Arguments @('verify', $containerEncryptedDestination)
        Remove-Item -LiteralPath $destination
        if (Test-Path -LiteralPath "$destination.sha256") { Remove-Item -LiteralPath "$destination.sha256" }
        $destination = $encryptedDestination
        $encryptionStatus = 'AES_256_GCM'
        $encryptionMetadata = @{ status = 'AES_256_GCM'; format = 'BSBKENC1'; algorithm = 'AES-256-GCM' }
    } else {
        $hashPlain = (Get-FileHash -Algorithm SHA256 -LiteralPath $destination).Hash.ToLowerInvariant()
        Set-Content -LiteralPath "$destination.sha256" -Value "$hashPlain  $(Split-Path -Leaf $destination)" -Encoding ASCII
    }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $destination).Hash.ToLowerInvariant()
    $recordedAt = (Get-Date).ToUniversalTime().ToString('o')
    $manifest = @{
        schema_version = 1
        archive = (Split-Path -Leaf $destination)
        backend = 'postgresql'
        created_at = $recordedAt
        size_bytes = ([System.IO.FileInfo]$destination).Length
        sha256 = $hash.ToLowerInvariant()
        backup_verification = 'PASSED'
        encryption = $encryptionMetadata
        restore_drill = @{ status = 'NOT_RUN'; row_counts = $null; error_type = $null; recorded_at = $recordedAt }
    } | ConvertTo-Json -Depth 5
    $manifestTemp = "$destination.json.tmp"
    [System.IO.File]::WriteAllText($manifestTemp, $manifest, (New-Object System.Text.UTF8Encoding -ArgumentList $false))
    Move-Item -LiteralPath $manifestTemp -Destination "$destination.json"
    Write-Host "PRE-UPGRADE POSTGRESQL BACKUP VERIFIED: $destination" -ForegroundColor Green
    Write-Host "SHA-256: $hash"
}
catch {
    Write-Host "PRE-UPGRADE BACKUP ERROR: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally { Pop-Location }
