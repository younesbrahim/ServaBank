param(
    [Parameter(Mandatory = $true)][string]$Url,
    [int]$TimeoutSeconds = 300
)

$ErrorActionPreference = 'Stop'
$baseUrl = $Url.TrimEnd('/')
$healthUrl = "$baseUrl/api/health/ready"
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$lastError = 'The service has not returned READY yet.'

Write-Host "Waiting for BankServices readiness: $healthUrl"
while ((Get-Date) -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 5
        if ($health.status -eq 'READY') {
            Write-Host "BankServices is READY. Database: $($health.database)" -ForegroundColor Green
            exit 0
        }
        $lastError = "Unexpected readiness response: $($health | ConvertTo-Json -Compress)"
    }
    catch {
        $lastError = $_.Exception.Message
    }
    Start-Sleep -Seconds 2
}

Write-Host "BankServices did not become ready within $TimeoutSeconds seconds." -ForegroundColor Red
Write-Host "Last check: $lastError"
exit 1
