$ErrorActionPreference = 'Stop'

# Stop only PIDs recorded by app/start.ps1.  This intentionally does not use
# taskkill /IM and cannot terminate unrelated Python or Node processes.
$AppRoot = (Resolve-Path (Join-Path $PSScriptRoot '.')).Path
$RuntimeFile = Join-Path (Join-Path $AppRoot 'log') 'runtime-pids.json'
if (-not (Test-Path -LiteralPath $RuntimeFile)) {
    Write-Host "No runtime PID manifest found; nothing was stopped."
    exit 0
}

try {
    $rawManifest = (Get-Content -LiteralPath $RuntimeFile -Raw).Trim()
    $records = if (-not $rawManifest -or $rawManifest -eq '[]') { @() } else { @(ConvertFrom-Json $rawManifest) }
}
catch { throw "Cannot read runtime PID manifest: $RuntimeFile" }

function Get-DescendantPids([int]$RootPid) {
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$RootPid" -ErrorAction SilentlyContinue)
    $result = @()
    foreach ($child in $children) {
        $result += [int]$child.ProcessId
        $result += Get-DescendantPids ([int]$child.ProcessId)
    }
    return $result
}

$stopped = @()
foreach ($record in $records) {
    $servicePid = [int]$record.pid
    $descendants = @(Get-DescendantPids $servicePid)
    foreach ($childPid in ($descendants | Sort-Object -Descending)) {
        if (Get-Process -Id $childPid -ErrorAction SilentlyContinue) {
            Stop-Process -Id $childPid -Force -ErrorAction SilentlyContinue
            $stopped += $childPid
        }
    }
    if (Get-Process -Id $servicePid -ErrorAction SilentlyContinue) {
        Stop-Process -Id $servicePid -Force -ErrorAction SilentlyContinue
        $stopped += $servicePid
    }
    Write-Host "[stop] $($record.name) PID $servicePid"
}

'[]' | Set-Content -LiteralPath $RuntimeFile -Encoding UTF8
Write-Host "Stopped $($stopped.Count) recorded process(es). Unrelated processes were not touched."
