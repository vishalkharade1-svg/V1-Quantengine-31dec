param([switch]$FullDependencyAudit)

$ErrorActionPreference = 'Continue'
$repoRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
Write-Host 'QuantEngine local diagnostics' -ForegroundColor Cyan
Write-Host "Project root: $repoRoot"
Write-Host "Git root: $(git -C $repoRoot rev-parse --show-toplevel 2>$null)"
Write-Host "Branch: $(git -C $repoRoot branch --show-current 2>$null)"
$localPython = ''
if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    $localPython = Join-Path $env:LOCALAPPDATA 'QuantEngine\venv\Scripts\python.exe'
}
if ($localPython -and (Test-Path -LiteralPath $localPython -PathType Leaf)) { $pythonToCheck = $localPython }
else { $pythonToCheck = (Get-Command python -ErrorAction SilentlyContinue).Source }
if ($pythonToCheck) {
    Write-Host "Python: $(& $pythonToCheck --version 2>&1)"
    $moduleCheck = 'import importlib.util,sys; names=("cryptography","httpx","websockets","dotenv","pandas","numpy","pyarrow"); missing=[name for name in names if importlib.util.find_spec(name) is None]; print("Required package modules: " + ("available" if not missing else "missing: " + ", ".join(missing))); sys.exit(bool(missing))'
    $moduleCheck | & $pythonToCheck -B -
    $modulesAvailable = ($LASTEXITCODE -eq 0)
    if ($FullDependencyAudit) {
        & $pythonToCheck -B -m pip check *> $null
        Write-Host "Dependency consistency: $(if ($LASTEXITCODE -eq 0) { 'pass' } else { 'problems found' })"
    } else {
        Write-Host 'Dependency consistency: not checked (rerun with -FullDependencyAudit for pip check)'
    }
    if (-not $modulesAvailable) { Write-Host 'Python package check: one or more required modules are unavailable.' -ForegroundColor Yellow }
} else { Write-Host 'Python: unavailable' -ForegroundColor Red }
if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'scripts\run_local_paper.py'))) {
    Write-Host 'Launcher: MISSING' -ForegroundColor Red
} else { Write-Host 'Launcher: present' -ForegroundColor Green }
$requiredSourceFiles = @(
    'main.py',
    'config\settings.py',
    'core\runtime\paper_main.py',
    'core\monitoring\workstation_application_api.py'
)
$missingSourceFiles = @($requiredSourceFiles | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $repoRoot $_) -PathType Leaf)
})
if ($missingSourceFiles.Count -eq 0) {
    Write-Host 'Source payload: complete for local PAPER startup' -ForegroundColor Green
} else {
    Write-Host ("Source payload: INCOMPLETE; missing {0}" -f ($missingSourceFiles -join ', ')) -ForegroundColor Red
    Write-Host 'Use the full QuantEngine repository checkout, not a partial/exported folder.' -ForegroundColor Yellow
}

function Get-LocalHttpStatus([string]$Uri) {
    $request = [System.Net.HttpWebRequest]::Create($Uri)
    $request.Method = 'GET'
    $request.Timeout = 2000
    $request.Proxy = $null
    $response = $null
    try {
        $response = $request.GetResponse()
        return ('HTTP {0}' -f [int]$response.StatusCode)
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            $response = $_.Exception.Response
            return ('HTTP {0}' -f [int]$response.StatusCode)
        }
        return 'UNAVAILABLE'
    } catch {
        return 'UNAVAILABLE'
    } finally {
        if ($response) { $response.Dispose() }
    }
}

function Get-LocalSetupState([string]$Uri) {
    $request = [System.Net.HttpWebRequest]::Create($Uri)
    $request.Method = 'GET'
    $request.Timeout = 2000
    $request.Proxy = $null
    $response = $null
    $reader = $null
    try {
        $response = $request.GetResponse()
        $reader = [System.IO.StreamReader]::new($response.GetResponseStream())
        $envelope = $reader.ReadToEnd() | ConvertFrom-Json
        $required = $envelope.data.initial_admin_required
        if ($required -is [bool]) {
            $state = if ($required) { 'first administrator required' }
                     else { 'administrator already configured' }
            return ('HTTP {0}; {1}' -f [int]$response.StatusCode, $state)
        }
        return ('HTTP {0}; setup response was incomplete' -f [int]$response.StatusCode)
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            $response = $_.Exception.Response
            return ('HTTP {0}; setup status unavailable' -f [int]$response.StatusCode)
        }
        return 'UNAVAILABLE'
    } catch {
        return 'UNAVAILABLE or invalid response'
    } finally {
        if ($reader) { $reader.Dispose() }
        if ($response) { $response.Dispose() }
    }
}

function Test-LocalPort([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    $pending = $null
    try {
        $pending = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $pending.AsyncWaitHandle.WaitOne(300)) { return $false }
        $client.EndConnect($pending)
        return $true
    } catch {
        return $false
    } finally {
        if ($pending) { $pending.AsyncWaitHandle.Dispose() }
        $client.Dispose()
    }
}

foreach ($port in @(8788, 8789)) {
    Write-Host "127.0.0.1:$port : $(if (Test-LocalPort $port) { 'LISTENING' } else { 'not listening' })"
}
Write-Host "Dashboard HTTP: $(Get-LocalHttpStatus 'http://127.0.0.1:8788/dashboard')"
Write-Host "Application API first-run status: $(Get-LocalSetupState 'http://127.0.0.1:8789/api/workstation/v1/setup/status')"

# A static dashboard can serve newly edited HTML while the already-running
# Python process still has older runtime modules in memory. Compare the
# recorded local process start time with the source files that define the
# launcher/runtime/API boundary; never stop or signal a process here.
if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    $instanceFile = Join-Path $env:LOCALAPPDATA 'QuantEngine\local-platform\instance.json'
    if (Test-Path -LiteralPath $instanceFile -PathType Leaf) {
        try {
            $instance = Get-Content -LiteralPath $instanceFile -Raw | ConvertFrom-Json
            $recordedRoot = [System.IO.Path]::GetFullPath([string]$instance.repo_root)
            if (-not $instance.pid -or $recordedRoot -ne $repoRoot) {
                Write-Host 'Runtime source freshness: UNKNOWN (instance record does not match this checkout).' -ForegroundColor Yellow
            } else {
                $runtimeProcess = Get-Process -Id ([int]$instance.pid) -ErrorAction SilentlyContinue
                if (-not $runtimeProcess) {
                    Write-Host 'Runtime source freshness: no registered process is running.' -ForegroundColor Yellow
                } else {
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
                    $newerFiles = @($sourceFiles | Where-Object {
                        $sourcePath = Join-Path $repoRoot $_
                        (Test-Path -LiteralPath $sourcePath -PathType Leaf) -and
                        (Get-Item -LiteralPath $sourcePath).LastWriteTime -gt $runtimeProcess.StartTime.AddSeconds(2)
                    })
                    if ($newerFiles.Count -gt 0) {
                        Write-Host ('Runtime source freshness: RESTART REQUIRED; newer source: {0}' -f ($newerFiles -join ', ')) -ForegroundColor Yellow
                        Write-Host 'Use .\stop_quantengine.ps1, then .\start_quantengine.ps1. This diagnostic does not stop the running process.'
                    } else {
                        Write-Host 'Runtime source freshness: no newer monitored PAPER/dashboard source detected.' -ForegroundColor Green
                    }
                }
            }
        } catch {
            Write-Host 'Runtime source freshness: UNKNOWN (local instance metadata could not be checked).' -ForegroundColor Yellow
        }
    } else {
        Write-Host 'Runtime source freshness: UNKNOWN (no registered local instance metadata).' -ForegroundColor Yellow
    }
}

if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    $root = Join-Path $env:LOCALAPPDATA 'QuantEngine'
    foreach ($relative in @('operator-auth\operators.sqlite3','paper-lifecycle','local-platform\instance.json')) {
        $path = Join-Path $root $relative
        Write-Host "$relative : $(if (Test-Path -LiteralPath $path) { 'present' } else { 'not created yet' })"
    }

    $marketProfilePath = Join-Path $root 'local-platform\market-data-profile.json'
    if (-not (Test-Path -LiteralPath $marketProfilePath -PathType Leaf)) {
        Write-Host 'Saved public PAPER market-data profile: DISABLED (not configured; no change made)'
    } else {
        try {
            $profileFile = Get-Item -LiteralPath $marketProfilePath -ErrorAction Stop
            if (($profileFile.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
                    $profileFile.Length -gt 65536) {
                throw 'profile path is linked or oversized'
            }
            $marketProfile = Get-Content -LiteralPath $marketProfilePath -Raw | ConvertFrom-Json
            if ($marketProfile.schema -notin @(
                    'quantengine.local-market-data-profile.v1',
                    'quantengine.local-market-data-profile.v2')) {
                throw 'profile schema is unsupported'
            }
            $transport = ([string]$marketProfile.transport).ToUpperInvariant()
            if ($transport -eq 'DISABLED') {
                if ($null -ne $marketProfile.max_age_seconds) {
                    throw 'disabled profile contains a freshness limit'
                }
                Write-Host 'Saved public PAPER market-data profile: DISABLED (next launch)'
            } elseif ($transport -eq 'DELTA_PUBLIC_REST') {
                if ($marketProfile.schema -eq 'quantengine.local-market-data-profile.v2' -and
                        $null -ne $marketProfile.symbols -and
                        $marketProfile.symbols -isnot [System.Array]) {
                    throw 'symbol selection is not a list'
                }
                $rawSymbols = @($marketProfile.symbols)
                $symbols = @($rawSymbols | ForEach-Object {
                    if ($_ -is [string]) {
                        $value = $_.Trim()
                        if ($value -match '^[A-Za-z0-9._:-]{1,32}$') {
                            $value.ToUpperInvariant()
                        }
                    }
                })
                if ($symbols.Count -eq 0) {
                    Write-Host 'Saved public PAPER market-data profile: NEEDS SYMBOL REVIEW (enabled profile has no explicit symbols)' -ForegroundColor Yellow
                } elseif ($symbols.Count -ne $rawSymbols.Count -or $symbols.Count -gt 20 -or
                        @($symbols | Select-Object -Unique).Count -ne $symbols.Count) {
                    Write-Host 'Saved public PAPER market-data profile: INVALID OR UNSUPPORTED (no changes made)' -ForegroundColor Yellow
                } else {
                    $ageValue = $marketProfile.max_age_seconds
                    if ($ageValue -is [bool] -or $ageValue -isnot [ValueType]) {
                        throw 'candle-age limit is not numeric'
                    }
                    $ageSeconds = [double]$ageValue
                    if ([double]::IsNaN($ageSeconds) -or [double]::IsInfinity($ageSeconds) -or
                            $ageSeconds -lt 0) {
                        throw 'candle-age limit is outside its supported range'
                    }
                    $ageText = $ageSeconds.ToString('0.################', [Globalization.CultureInfo]::InvariantCulture)
                    Write-Host ('Saved public PAPER market-data profile: DELTA_PUBLIC_REST for {0}; max candle age {1}s; applies next launch only' -f ($symbols -join ', '), $ageText)
                }
            } else {
                Write-Host 'Saved public PAPER market-data profile: INVALID OR UNSUPPORTED (no changes made)' -ForegroundColor Yellow
            }
        } catch {
            Write-Host 'Saved public PAPER market-data profile: INVALID OR UNREADABLE (details omitted)' -ForegroundColor Yellow
        }
    }

    $capitalProfilePath = Join-Path $root 'local-platform\paper-account-profile.json'
    if (-not (Test-Path -LiteralPath $capitalProfilePath -PathType Leaf)) {
        Write-Host 'Saved virtual starting-capital profile: not configured; explicit per-instrument setup may be required'
    } else {
        try {
            $profileFile = Get-Item -LiteralPath $capitalProfilePath -ErrorAction Stop
            if (($profileFile.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
                    $profileFile.Length -gt 65536) {
                throw 'profile path is linked or oversized'
            }
            $capitalProfile = Get-Content -LiteralPath $capitalProfilePath -Raw | ConvertFrom-Json
            if ($capitalProfile.schema -ne 'quantengine.local-paper-account-profile.v1' -or
                    $capitalProfile.starting_balances -isnot [System.Management.Automation.PSCustomObject]) {
                throw 'profile schema is unsupported'
            }
            $seedCount = @($capitalProfile.starting_balances.PSObject.Properties).Count
            if ($seedCount -gt 0) {
                Write-Host "Saved virtual starting-capital profile: $seedCount instrument seed(s), amounts hidden; applies next launch only"
            } else {
                Write-Host 'Saved virtual starting-capital profile: no explicit instrument seeds found'
            }
        } catch {
            Write-Host 'Saved virtual starting-capital profile: INVALID OR UNREADABLE (details omitted)' -ForegroundColor Yellow
        }
    }
} else {
    Write-Host 'Local profile status: unavailable because LOCALAPPDATA is not set.' -ForegroundColor Yellow
}

$sidPolicy = -not [string]::IsNullOrWhiteSpace($env:PAPER_OPERATOR_AUTH_OWNER_SID) -and
             -not [string]::IsNullOrWhiteSpace($env:PAPER_OPERATOR_AUTH_ALLOWED_SIDS)
Write-Host "Manual SID variables: $(if ($sidPolicy) { 'present (values hidden)' } else { 'not set; local launcher uses current-user ACL mode' })"
Write-Host 'Secrets: values are not displayed.'
