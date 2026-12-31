$ErrorActionPreference = 'Stop'
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $repoRoot

if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'scripts\run_local_paper.py'))) {
    throw "QuantEngine launcher is missing from $repoRoot"
}
$requiredSourceFiles = @(
    'main.py',
    'config\settings.py',
    'core\runtime\paper_main.py',
    'core\monitoring\workstation_application_api.py'
)
$missingSourceFiles = @($requiredSourceFiles | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $repoRoot $_) -PathType Leaf)
})
if ($missingSourceFiles.Count -gt 0) {
    throw (("This folder is not a complete QuantEngine source checkout: {0}. " -f $repoRoot) +
          ("Missing required source files: {0}. Open PowerShell in the full " -f ($missingSourceFiles -join ', ')) +
          'repository folder and rerun .\start_quantengine.ps1.')
}
if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { throw 'LOCALAPPDATA is unavailable for this Windows user.' }
$localRoot = Join-Path $env:LOCALAPPDATA 'QuantEngine'

function Test-LocalPort([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $pending = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $pending.AsyncWaitHandle.WaitOne(300)) { return $false }
        $client.EndConnect($pending)
        return $true
    } catch { return $false }
    finally { $client.Dispose() }
}

function Test-LocalEndpoint([string]$Uri) {
    $request = [System.Net.HttpWebRequest]::Create($Uri)
    $request.Method = 'GET'
    $request.Timeout = 2000
    $request.Proxy = $null
    $response = $null
    try {
        $response = $request.GetResponse()
        return ([int]$response.StatusCode -eq 200)
    } catch { return $false }
    finally { if ($response) { $response.Dispose() } }
}

$occupiedPorts = @(@(8788, 8789) | Where-Object { Test-LocalPort $_ })
if ($occupiedPorts.Count -gt 0) {
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 8788,8789 `
        -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -eq '127.0.0.1' })
    $listenerPorts = @($listeners | Select-Object -ExpandProperty LocalPort -Unique)
    $listenerPids = @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)
    if ($listenerPorts.Count -eq 2 -and $listenerPids.Count -eq 1) {
        $runningPid = [int]$listenerPids[0]
        $instancePath = Join-Path $localRoot 'local-platform\instance.json'
        $instance = $null
        if (Test-Path -LiteralPath $instancePath -PathType Leaf) {
            try { $instance = Get-Content -LiteralPath $instancePath -Raw | ConvertFrom-Json }
            catch { $instance = $null }
        }
        $processInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $runningPid" `
            -ErrorAction SilentlyContinue
        $expectedRunner = Join-Path $repoRoot 'scripts\run_local_paper.py'
        $recordMatches = $instance -and $instance.pid -eq $runningPid -and
            $instance.repo_root -and
            ([System.IO.Path]::GetFullPath([string]$instance.repo_root) -eq $repoRoot)
        $processCommandLine = [string]$processInfo.CommandLine
        $processMatches = $processInfo -and $processCommandLine -and
            (($processCommandLine.IndexOf($expectedRunner, [StringComparison]::OrdinalIgnoreCase) -ge 0) -or
             ($processCommandLine.IndexOf('scripts\run_local_paper.py', [StringComparison]::OrdinalIgnoreCase) -ge 0) -or
             ($processCommandLine.IndexOf('scripts/run_local_paper.py', [StringComparison]::OrdinalIgnoreCase) -ge 0))
        if ($recordMatches -and $processMatches) {
            $runningProcess = Get-Process -Id $runningPid -ErrorAction Stop
            $sourceFiles = @(
                'start_quantengine.ps1', 'scripts\run_local_paper.py', 'main.py',
                'config\settings.py', 'core\local_platform_control.py',
                'core\local_platform_backup.py', 'core\local_market_data_profile.py',
                'core\local_paper_account_profile.py', 'core\runtime\paper_main.py',
                'core\runtime\paper_runtime.py', 'core\monitoring\service.py',
                'core\monitoring\paper_workstation.py',
                'core\monitoring\workstation_application_api.py',
                'core\monitoring\research_backtest_service.py',
                'core\research\discovery\campaign_registry.py',
                'core\research\discovery\candidate_space.py',
                'core\research\evaluation\ranking.py',
                'core\monitoring\dashboard.html', 'core\paper_trading\operator_auth.py',
                'core\paper_trading\operator_acl.py',
                'core\paper_trading\paper_trading_engine.py',
                'core\paper_trading\paper_lifecycle_store.py', 'core\risk\costs.py',
                'core\risk\trading_policy.py', 'core\risk\risk_engine.py',
                'backtesting\backtester.py'
            )
            $newerSources = @($sourceFiles | Where-Object {
                $sourcePath = Join-Path $repoRoot $_
                (Test-Path -LiteralPath $sourcePath -PathType Leaf) -and
                (Get-Item -LiteralPath $sourcePath).LastWriteTime -gt $runningProcess.StartTime.AddSeconds(2)
            })
            if ($newerSources.Count -gt 0) {
                throw ("QuantEngine is already running from this checkout, but newer source files " +
                    ("require a restart: {0}. Run .\stop_quantengine.ps1, then " -f ($newerSources -join ', ')) +
                    '.\start_quantengine.ps1. The running process was left untouched.')
            }
            if ((Test-LocalEndpoint 'http://127.0.0.1:8788/dashboard') -and
                    (Test-LocalEndpoint 'http://127.0.0.1:8789/api/workstation/v1/setup/status')) {
                Write-Host 'QuantEngine local PAPER is already running and its dashboard/API health checks passed.' -ForegroundColor Green
                Write-Host 'Opening the existing dashboard; no second engine process was started.'
                Start-Process 'http://127.0.0.1:8788/dashboard'
                return
            }
            throw 'QuantEngine is already running from this checkout, but one or more local health checks failed. Run .\diagnose_quantengine.ps1; the process was left untouched.'
        }
    }
    throw ("Local service port(s) {0} are already in use by an unverified or different process. " -f
        ($occupiedPorts -join ', ')) +
        'No process was stopped. Run .\diagnose_quantengine.ps1 before retrying.'
}

$basePython = Get-Command python -ErrorAction SilentlyContinue
if ($basePython) {
    $baseVersionOutput = & $basePython.Source -B -c 'import sys; print(sys.version_info[0],sys.version_info[1],sep=chr(46))'
    $baseVersionExitCode = $LASTEXITCODE
    $baseVersion = [string]::Join('', @($baseVersionOutput)).Trim()
    if ($baseVersionExitCode -ne 0) { $baseVersion = '' }
} else { $baseVersion = '' }
if ([string]::IsNullOrWhiteSpace($baseVersion) -or $baseVersion -ne '3.12') {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if (-not $pyLauncher) { throw 'Python 3.12 was not found. Install Python 3.12 and rerun this launcher.' }
    $basePythonPath = & $pyLauncher.Source -3.12 -c 'import sys; print(sys.executable)'
    if ($LASTEXITCODE -ne 0 -or -not $basePythonPath) { throw 'Python 3.12 was not found through the Windows Python launcher.' }
} else { $basePythonPath = $basePython.Source }

$venvPath = Join-Path $localRoot 'venv'
$pythonPath = Join-Path $venvPath 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    New-Item -ItemType Directory -Path $localRoot -Force | Out-Null
    Write-Host 'Creating the local Python 3.12 environment (one-time setup)…'
    & $basePythonPath -m venv $venvPath
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python environment.' }
    & $pythonPath -B -m pip install -r (Join-Path $repoRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Resolve the pip output above, then rerun; startup will not reinstall on every launch.' }
}
$pythonVersionOutput = & $pythonPath -B -c 'import sys; print(sys.version_info[0],sys.version_info[1],sep=chr(46))'
$pythonVersionExitCode = $LASTEXITCODE
$pythonVersion = ($pythonVersionOutput | Out-String).Trim()
if ($pythonVersionExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($pythonVersion) -or $pythonVersion -ne '3.12') { throw 'The local environment is not running Python 3.12.' }
& $pythonPath -B -c 'import cryptography, httpx, websockets, dotenv, pandas, numpy, pyarrow'
if ($LASTEXITCODE -ne 0) { throw 'A required QuantEngine Python dependency is missing. Install requirements.txt once, then rerun this launcher.' }
& $pythonPath -B -m pip check
if ($LASTEXITCODE -ne 0) { throw 'The selected Python environment has dependency conflicts. Resolve them before starting QuantEngine.' }

$operatorDb = Join-Path $localRoot 'operator-auth\operators.sqlite3'
$environmentNames = @('PAPER_OPERATOR_AUTH_DB', 'PAPER_LOCAL_DEVELOPMENT_AUTH',
                      'PAPER_WORKSTATION_APP_API_ENABLED', 'PAPER_MONITORING_TOKEN')
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$process = $null
try {
    $env:PAPER_OPERATOR_AUTH_DB = $operatorDb
    $env:PAPER_LOCAL_DEVELOPMENT_AUTH = 'True'
    $env:PAPER_WORKSTATION_APP_API_ENABLED = 'True'
    if ([string]::IsNullOrWhiteSpace($env:PAPER_MONITORING_TOKEN)) {
        $env:PAPER_MONITORING_TOKEN = [guid]::NewGuid().ToString('N')
    }

    Write-Host 'QuantEngine local development platform' -ForegroundColor Cyan
    Write-Host 'Execution mode: PAPER only; LIVE execution disabled.' -ForegroundColor Green
    Write-Host 'Starting local backend and authenticated workstation…'
    Write-Host 'The browser is only a client; closing it will not stop this backend.'
    $process = Start-Process -FilePath $pythonPath `
        -ArgumentList @('-B', ('"{0}"' -f (Join-Path $repoRoot 'scripts\run_local_paper.py'))) `
        -WorkingDirectory $repoRoot -NoNewWindow -PassThru
    $dashboardReady = $false
    $applicationApiReady = $false
    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    while ([DateTime]::UtcNow -lt $deadline) {
        $process.Refresh()
        if ($process.HasExited) {
            throw "QuantEngine stopped during startup (exit code $($process.ExitCode)). Review the Python output above."
        }
        if (-not $dashboardReady) {
            $dashboardReady = Test-LocalEndpoint 'http://127.0.0.1:8788/dashboard'
        }
        if (-not $applicationApiReady) {
            $applicationApiReady = Test-LocalEndpoint 'http://127.0.0.1:8789/api/workstation/v1/setup/status'
        }
        if ($dashboardReady -and $applicationApiReady) { break }
        Start-Sleep -Milliseconds 500
    }
    if (-not ($dashboardReady -and $applicationApiReady)) {
        throw 'Local dashboard page and first-run application API health checks did not both return HTTP 200 within 90 seconds.'
    }
    try {
        $setup = Invoke-RestMethod -Method Get `
            -Uri 'http://127.0.0.1:8789/api/workstation/v1/setup/status' `
            -TimeoutSec 3
        if ($setup.data.initial_admin_required -eq $true) {
            Write-Host 'Browser setup: create your local PAPER administrator on first use.' -ForegroundColor Yellow
        } elseif ($setup.data.initial_admin_required -eq $false) {
            Write-Host 'Browser sign-in: use the existing local PAPER administrator; no account was reset.' -ForegroundColor Yellow
        } else {
            Write-Host 'Browser sign-in setup state is unknown; review the local API startup output.' -ForegroundColor Yellow
        }
    } catch {
        Write-Host 'Browser sign-in setup state could not be read; review the local API startup output.' -ForegroundColor Yellow
    }
    Write-Host 'Dashboard: http://127.0.0.1:8788/dashboard' -ForegroundColor Green
    Write-Host 'Application API: listening on 127.0.0.1:8789' -ForegroundColor Green
    Write-Host 'Opening the dashboard. Keep this PowerShell window open.'
    Start-Process 'http://127.0.0.1:8788/dashboard'
    Write-Host 'Stop safely: run .\stop_quantengine.ps1 in another PowerShell window, or press Ctrl+C here.'
    Wait-Process -Id $process.Id
} finally {
    if ($process) {
        $process.Refresh()
        if (-not $process.HasExited) {
            Write-Host 'Requesting graceful local shutdown…' -ForegroundColor Yellow
            & (Join-Path $repoRoot 'stop_quantengine.ps1')
            Wait-Process -Id $process.Id -ErrorAction SilentlyContinue
        }
    }
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
}
