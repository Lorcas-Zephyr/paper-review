$ErrorActionPreference = 'Stop'

# Academic paper review system - safe Windows launcher.
# Only services started by this script are recorded in log/runtime-pids.json.
# Existing healthy services are reused; unknown processes are never killed.

$AppRoot = (Resolve-Path (Join-Path $PSScriptRoot '.')).Path
$WorkspaceRoot = (Resolve-Path (Join-Path $AppRoot '..')).Path
$Python = Join-Path $WorkspaceRoot '.venv\Scripts\python.exe'
$Npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$LogDir = Join-Path $AppRoot 'log'
$RuntimeFile = Join-Path $LogDir 'runtime-pids.json'

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Repository virtualenv Python not found: $Python"
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Import-DotEnv([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) { continue }
        if ($trimmed.StartsWith('export ')) { $trimmed = $trimmed.Substring(7).Trim() }
        $pair = $trimmed -split '=', 2
        if ($pair.Count -ne 2) { continue }
        $key = $pair[0].Trim()
        $value = $pair[1].Trim()
        if (($value.StartsWith('"') -and $value.EndsWith('"')) -or
            ($value.StartsWith("'") -and $value.EndsWith("'"))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        if ($key) { [Environment]::SetEnvironmentVariable($key, $value, 'Process') }
    }
}

Import-DotEnv (Join-Path $AppRoot '.env')
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONPATH = "$AppRoot;$($env:PYTHONPATH)"
$env:HF_HUB_OFFLINE = if ($env:HF_HUB_OFFLINE) { $env:HF_HUB_OFFLINE } else { '1' }
$env:TRANSFORMERS_OFFLINE = if ($env:TRANSFORMERS_OFFLINE) { $env:TRANSFORMERS_OFFLINE } else { '1' }
$env:MINERU_MODEL_SOURCE = if ($env:MINERU_MODEL_SOURCE) { $env:MINERU_MODEL_SOURCE } else { 'local' }
$env:MINERU_DEVICE_MODE = if ($env:MINERU_DEVICE_MODE) { $env:MINERU_DEVICE_MODE } else { 'cuda' }

function Test-Healthy([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 400)
    } catch { return $false }
}

function Test-PortInUse([int]$Port) {
    try {
        return $null -ne (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1)
    } catch {
        return ((netstat -ano -p tcp | Select-String -Pattern (":$Port\s+.*LISTENING")) -ne $null)
    }
}

$services = @(
    [pscustomobject]@{ Name='pdf_api'; Port=5000; Health='http://127.0.0.1:5000/api/health'; Cwd='pdf_api'; File=$Python; Args=@('-u','main.py') },
    [pscustomobject]@{ Name='pdf_to_md'; Port=8002; Health='http://127.0.0.1:8002/health'; Cwd='pdf_to_md'; File=$Python; Args=@('-u','main.py') },
    [pscustomobject]@{ Name='audit_citation'; Port=8005; Health='http://127.0.0.1:8005/health'; Cwd='audit_citation'; File=$Python; Args=@('-u','-m','uvicorn','main:app','--host','0.0.0.0','--port','8005') },
    [pscustomobject]@{ Name='audit_experiment'; Port=8006; Health='http://127.0.0.1:8006/health'; Cwd='audit_experiment'; File=$Python; Args=@('-u','group6_api_server.py') },
    [pscustomobject]@{ Name='audit_format'; Port=8007; Health='http://127.0.0.1:8007/health'; Cwd='audit_format'; File=$Python; Args=@('-u','main.py') },
    [pscustomobject]@{ Name='audit_logic'; Port=8008; Health='http://127.0.0.1:8008/health'; Cwd='audit_logic'; File=$Python; Args=@('-u','-m','uvicorn','src.logic_auditor.main:app','--host','0.0.0.0','--port','8008') },
    [pscustomobject]@{ Name='audit_reflection'; Port=8009; Health='http://127.0.0.1:8009/health'; Cwd='audit_reflection'; File=$Python; Args=@('-u','main.py') },
    [pscustomobject]@{ Name='orchestrator'; Port=7861; Health='http://127.0.0.1:7861/health'; Cwd='orchestrator'; File=$Python; Args=@('-u','-m','uvicorn','orchestrator:app','--host','127.0.0.1','--port','7861') },
    [pscustomobject]@{ Name='frontend'; Port=3000; Health='http://127.0.0.1:3000/'; Cwd='website'; File=$Npm; Args=@('start') }
)

$records = @()
if (Test-Path -LiteralPath $RuntimeFile) {
    try {
        $old = Get-Content -LiteralPath $RuntimeFile -Raw | ConvertFrom-Json
        foreach ($item in @($old)) {
            if ($item.pid -and (Get-Process -Id ([int]$item.pid) -ErrorAction SilentlyContinue)) { $records += $item }
        }
    } catch { $records = @() }
}

foreach ($service in $services) {
    if (Test-Healthy $service.Health) {
        Write-Host "[reuse] $($service.Name) is healthy on port $($service.Port)" -ForegroundColor Green
        continue
    }
    if (Test-PortInUse $service.Port) {
        throw "Port $($service.Port) is occupied but $($service.Name) is not healthy. No process was stopped."
    }

    $cwd = Join-Path $AppRoot $service.Cwd
    $stdout = Join-Path $LogDir "$($service.Name).runtime.stdout.log"
    $stderr = Join-Path $LogDir "$($service.Name).runtime.stderr.log"
    Write-Host "[start] $($service.Name) on port $($service.Port)"

    if ($service.Name -eq 'frontend') {
        $env:PORT = [string]$service.Port
    }
    $process = Start-Process -FilePath $service.File -ArgumentList $service.Args -WorkingDirectory $cwd -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $records += [pscustomobject]@{ name=$service.Name; pid=$process.Id; port=$service.Port; started_at=(Get-Date).ToString('o') }
}

if ($records.Count -eq 0) {
    '[]' | Set-Content -LiteralPath $RuntimeFile -Encoding UTF8
} else {
    $records | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $RuntimeFile -Encoding UTF8
}
Start-Sleep -Seconds 2
foreach ($service in $services) {
    if (Test-Healthy $service.Health) {
        Write-Host "[health] $($service.Name) OK" -ForegroundColor Green
    } else {
        Write-Warning "[health] $($service.Name) not ready yet; inspect $LogDir\$($service.Name).runtime.stderr.log"
    }
}

Write-Host "Frontend: http://localhost:3000" -ForegroundColor Cyan
Write-Host "Runtime PID manifest: $RuntimeFile" -ForegroundColor Cyan
