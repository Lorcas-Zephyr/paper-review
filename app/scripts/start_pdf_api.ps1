param(
    [int]$Port = 5000,
    [int]$HealthTimeoutSeconds = 30
)

$ErrorActionPreference = 'Stop'
$AppRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $AppRoot '..\.venv\Scripts\python.exe'
$LogDir = Join-Path $AppRoot 'log'
$StdoutLog = Join-Path $LogDir 'pdf_api.stdout.log'
$StderrLog = Join-Path $LogDir 'pdf_api.stderr.log'

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Virtual environment Python not found: $Python"
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($listener) {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 3
        if ($health.status -eq 'healthy') {
            Write-Output "pdf_api already healthy on http://127.0.0.1:$Port"
            exit 0
        }
    } catch {
        throw "Port $Port is already occupied by PID $($listener.OwningProcess), but pdf_api health check failed."
    }
}

$process = Start-Process -FilePath $Python `
    -ArgumentList @('-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', "$Port") `
    -WorkingDirectory (Join-Path $AppRoot 'pdf_api') `
    -RedirectStandardOutput $StdoutLog `
    -RedirectStandardError $StderrLog `
    -WindowStyle Hidden `
    -PassThru

$deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds)
do {
    Start-Sleep -Milliseconds 500
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 2
        if ($health.status -eq 'healthy') {
            Write-Output "pdf_api started (PID $($process.Id)): http://127.0.0.1:$Port"
            exit 0
        }
    } catch {
        # The service may need a few seconds to import its dependencies.
    }
} while ((Get-Date) -lt $deadline)

if (-not $process.HasExited) {
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
}
throw "pdf_api did not become healthy within $HealthTimeoutSeconds seconds. See $StderrLog"
