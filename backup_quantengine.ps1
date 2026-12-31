<#
  One-command offline backup / verify / restore of non-secret QuantEngine local state.

    .\backup_quantengine.ps1                      # stop QuantEngine first, then back up
    .\backup_quantengine.ps1 -Verify  <archive>   # check hashes and SQLite integrity
    .\backup_quantengine.ps1 -Restore <archive>   # restore into absent/identical state only

  This wraps scripts\local_platform_data.py. It does not change what is backed up:
  PAPER lifecycle stores, local backtest history and non-secret profiles. Operator-auth
  data and the machine-bound exchange credential vault are deliberately excluded, so on a
  new laptop you create the administrator again and re-enter read-only API keys.
  QuantEngine must be stopped (.\stop_quantengine.ps1); the underlying tool refuses to run
  while it is running. Archives are written outside the QuantEngine data directory and
  never overwrite an existing file.
#>
[CmdletBinding(DefaultParameterSetName = 'Backup')]
param(
    [Parameter(ParameterSetName = 'Verify')][string]$Verify,
    [Parameter(ParameterSetName = 'Restore')][string]$Restore
)
$ErrorActionPreference = 'Stop'
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot
if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { throw 'LOCALAPPDATA is unavailable for this Windows user.' }
$tool = Join-Path $repoRoot 'scripts\local_platform_data.py'
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) { throw "Missing $tool; run this from the full QuantEngine folder." }
$python = Join-Path $env:LOCALAPPDATA 'QuantEngine\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The QuantEngine virtual environment was not found. Run .\start_quantengine.ps1 once first, then stop it and retry.'
}
if ($PSCmdlet.ParameterSetName -eq 'Verify') {
    & $python -B $tool verify (Resolve-Path -LiteralPath $Verify).Path
} elseif ($PSCmdlet.ParameterSetName -eq 'Restore') {
    Write-Host 'Restore only writes into absent or identical state paths and never merges stores.' -ForegroundColor Yellow
    & $python -B $tool restore (Resolve-Path -LiteralPath $Restore).Path
} else {
    $folder = Join-Path ([Environment]::GetFolderPath('UserProfile')) 'QuantEngine-backups'
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $archive = Join-Path $folder ('quantengine-state-{0}.zip' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
    & $python -B $tool backup $archive
    if ($LASTEXITCODE -eq 0) {
        & $python -B $tool verify $archive
        if ($LASTEXITCODE -eq 0) { Write-Host ("Backup verified: {0}" -f $archive) -ForegroundColor Green }
    }
}
if ($LASTEXITCODE -ne 0) {
    throw 'Backup operation was refused or failed (see message above). If QuantEngine is running, run .\stop_quantengine.ps1 first.'
}
