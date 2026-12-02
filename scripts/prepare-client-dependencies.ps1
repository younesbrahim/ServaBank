[CmdletBinding()]
param(
    [switch]$SkipAudit,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$MinimumNode = [version]'22.13.0'

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory
    )
    Push-Location $WorkingDirectory
    try {
        & $FilePath @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "Command failed with exit code $LASTEXITCODE`: $FilePath $($Arguments -join ' ')"
        }
    }
    finally {
        Pop-Location
    }
}

$NodeCommand = Get-Command node -ErrorAction SilentlyContinue
$NpmCommand = Get-Command npm.cmd -ErrorAction SilentlyContinue
$NpxCommand = Get-Command npx.cmd -ErrorAction SilentlyContinue
$PythonCommand = Get-Command python -ErrorAction SilentlyContinue
if (-not $NodeCommand -or -not $NpmCommand -or -not $NpxCommand -or -not $PythonCommand) {
    throw 'Node.js, npm.cmd, npx.cmd and Python must be installed and available on PATH.'
}

$NodeVersionText = (& $NodeCommand.Source -p "process.versions.node").Trim()
$NodeVersion = [version]$NodeVersionText
if ($NodeVersion -lt $MinimumNode) {
    throw "Node.js $MinimumNode or newer is required; found $NodeVersionText."
}

$Validator = Join-Path $RepoRoot 'scripts/check_client_manifests.py'
$ClientRoot = Join-Path $RepoRoot 'frontend'
Write-Host 'Preparing web frontend dependencies...' -ForegroundColor Cyan
Invoke-Checked -FilePath $PythonCommand.Source -Arguments @($Validator, '--root', $RepoRoot) -WorkingDirectory $RepoRoot
Invoke-Checked -FilePath $NpmCommand.Source -Arguments @('install', '--package-lock-only', '--ignore-scripts', '--no-audit', '--no-fund') -WorkingDirectory $ClientRoot
Invoke-Checked -FilePath $PythonCommand.Source -Arguments @($Validator, '--root', $RepoRoot, '--require-lockfiles') -WorkingDirectory $RepoRoot
Invoke-Checked -FilePath $NpmCommand.Source -Arguments @('ci', '--no-audit', '--no-fund') -WorkingDirectory $ClientRoot
if (-not $SkipAudit) {
    Invoke-Checked -FilePath $NpmCommand.Source -Arguments @('audit', '--audit-level=high') -WorkingDirectory $ClientRoot
}
if (-not $SkipBuild) {
    Invoke-Checked -FilePath $NpmCommand.Source -Arguments @('run', 'build') -WorkingDirectory $ClientRoot
}
Invoke-Checked -FilePath $PythonCommand.Source -Arguments @($Validator, '--root', $RepoRoot, '--require-lockfiles') -WorkingDirectory $RepoRoot
Write-Host 'Web frontend dependency preparation completed. Review and commit frontend/package-lock.json.' -ForegroundColor Green
