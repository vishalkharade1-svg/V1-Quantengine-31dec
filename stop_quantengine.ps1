$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { throw 'LOCALAPPDATA is unavailable for this Windows user.' }
$stateDirectory = Join-Path $env:LOCALAPPDATA 'QuantEngine\local-platform'
$instancePath = Join-Path $stateDirectory 'instance.json'
$requestPath = Join-Path $stateDirectory 'stop-request.json'
if (-not (Test-Path -LiteralPath $instancePath -PathType Leaf)) {
    Write-Host 'No active QuantEngine local instance was found.'
    return
}
$instance = Get-Content -LiteralPath $instancePath -Raw | ConvertFrom-Json
if (-not $instance.pid -or -not $instance.repo_root -or -not $instance.nonce) {
    throw 'Instance record is incomplete; refusing to signal a process.'
}
$liveProcess = Get-Process -Id ([int]$instance.pid) -ErrorAction SilentlyContinue
if (-not $liveProcess) {
    Write-Host 'The recorded process is no longer running; stale local instance metadata remains for inspection.' -ForegroundColor Yellow
    return
}
$target = $null
for ($attempt = 0; $attempt -lt 10 -and -not $target; $attempt++) {
    $target = Get-CimInstance Win32_Process -Filter "ProcessId = $($instance.pid)" -ErrorAction SilentlyContinue
    if (-not $target) { Start-Sleep -Milliseconds 100 }
}
if (-not $target) { throw 'The process is running but its command line could not be verified; refusing to signal it.' }
$expectedScript = Join-Path ([System.IO.Path]::GetFullPath([string]$instance.repo_root)) 'scripts\run_local_paper.py'
$commandLine = [string]$target.CommandLine
$matchesLauncher = $commandLine.IndexOf($expectedScript, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
    $commandLine.IndexOf('scripts\run_local_paper.py', [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
    $commandLine.IndexOf('scripts/run_local_paper.py', [StringComparison]::OrdinalIgnoreCase) -ge 0
if (-not $commandLine -or -not $matchesLauncher) {
    throw 'The recorded PID does not match the QuantEngine launcher; refusing to signal it.'
}
$request = @{ nonce = [string]$instance.nonce } | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText($requestPath, $request, [System.Text.UTF8Encoding]::new($false))
Write-Host 'Graceful stop requested. Waiting for services and PAPER lifecycle shutdown…'
for ($i = 0; $i -lt 90; $i++) {
    Start-Sleep -Seconds 1
    $stillRunning = Get-Process -Id ([int]$instance.pid) -ErrorAction SilentlyContinue
    if (-not $stillRunning) {
        Write-Host 'QuantEngine stopped cleanly.' -ForegroundColor Green
        return
    }
}
throw 'The process did not stop within 90 seconds. It was not force-terminated; inspect the startup console.'
