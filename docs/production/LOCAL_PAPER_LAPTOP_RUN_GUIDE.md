# Local Laptop PAPER Run Guide

**Status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

This guide starts the existing application in its PAPER branch for local
inspection. It does not save a strategy target, activate a strategy, enable a
control API, connect to a broker, or place orders.

## What this launch does

[`scripts/run_local_paper.py`](../../scripts/run_local_paper.py) removes
broker, control, and remote gateway credential variables from the child
process before importing the application. It disables `.env` loading and
forces `EXECUTION_MODE=PAPER`, `PAPER_MODE=True`, `LIVE_MODE=False`,
`ALLOW_LIVE=False`, and `LIVE_EXECUTE=False`. The mutable Control API and
remote gateway remain disabled. The one-command local launcher creates an
ephemeral monitoring token in its process environment and starts the loopback
monitoring and authenticated application APIs. The token is not printed or
written to browser storage. The PAPER lifecycle SQLite files are stored under:

`%LOCALAPPDATA%\QuantEngine\paper-lifecycle`

The parent terminal's environment is not changed. The repository `.env` file
is not loaded or edited.

Directly running `python scripts/run_local_paper.py` also enables the
authenticated local workstation by default. It selects the operator database
under `%LOCALAPPDATA%\QuantEngine\operator-auth` and enables the local
first-run administrator flow; no environment-variable setup, SID entry, or
operator-admin CLI command is needed. Set
`PAPER_WORKSTATION_APP_API_ENABLED=False` only when intentionally launching the
legacy read-only monitoring surface without browser sign-in.

The verified market-data transport defaults to disabled. An authenticated
local administrator can choose the next-launch transport and set an
operator-selected maximum candle age in **Market Data → Local PAPER startup
market-data source**. There is no built-in age default. The age check uses the
candle bucket-start timestamp, so the chosen tolerance must account for the
candle duration and delivery delay. Saving the profile does not change a
running engine; restart QuantEngine to apply it. The launcher ignores inherited
feed-selection environment variables so a stale shell value cannot override
the saved local choice. The same panel loads the public Delta Global product
catalog and saves a multi-symbol selection for the next launch. The catalog is
for symbol selection only: its rows are explicitly marked as not contract
verified, so selecting a symbol does not satisfy PAPER contract admission or
arm new entries. Clearing the selection restores the repository-configured
symbols.

## Daily startup

Use the complete working checkout at
`C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`. On this workstation,
`C:\Users\Admin\Downloads\ORIGINAL-QUANTENGINE-30OCT-main` is an exported
folder without Git metadata and is missing the local launcher and runner; it
is not a runnable copy of the working tree.

Open PowerShell and run:

```powershell
Set-Location -LiteralPath 'C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT'
.\start_quantengine.ps1
```

The launcher checks for Python 3.12, creates a virtual environment under
`%LOCALAPPDATA%\QuantEngine\venv` and installs the pinned requirements only
the first time, then checks dependencies and local service ports. It starts
the existing application through `scripts/run_local_paper.py`, sets PAPER-only
mode, enables the loopback workstation API, and opens
`http://127.0.0.1:8788/dashboard`. Keep the PowerShell window open; closing the
browser does not stop the backend.

After sign-in, Overview reports **Runtime source freshness**. `CURRENT` means
the bounded set of PAPER runtime and dashboard source files has no modification
time newer than the active local process record; it does not compare file
contents. `RESTART_REQUIRED` lists files edited after that process started;
stop and relaunch with the commands below before testing those edits. `UNKNOWN`
means the process record could not be matched safely. This check is diagnostic
only and never restarts the application.

The sign-in/setup screen also shows the backend freshness state before
authentication. If an older server does not provide that field, the page reports
`UNKNOWN` and points to `diagnose_quantengine.ps1`; the launcher performs its own
freshness check before opening the dashboard.

Run this command from the full repository checkout. Before creating or using
the local Python environment, startup checks for the application entrypoint,
settings module, PAPER runtime builder, and workstation API. A partial or
exported folder missing source files is rejected with their names, before a
later Python import error. `.\diagnose_quantengine.ps1` reports the same
source-payload check.

On the first run, create an administrator on the dashboard using the explicit
first-run form. Choose a unique password of at least 12 characters. No default
account is created. The operator database is stored under
`%LOCALAPPDATA%\QuantEngine\operator-auth`. In local development mode its
Windows ACL is scoped automatically to the current Windows user; the normal
workflow does not require manual SID variables or the provisioning CLI. The
production and non-development authentication path continues to require its
explicit SID policy.

### First-run sign-in troubleshooting

The dashboard chooses between administrator creation and normal sign-in from
the local API's setup-status response. With the local PAPER launcher running,
inspect that non-secret state in PowerShell:

```powershell
$setup = Invoke-RestMethod `
  -Uri 'http://127.0.0.1:8789/api/workstation/v1/setup/status'
$setup.data.initial_admin_required
```

`True` means the browser should offer first-administrator setup. `False` means
the configured local operator database already contains an administrator, so
the dashboard correctly shows sign-in. It does not mean the login password is
known or recoverable. Do not delete, replace, or manually edit
`%LOCALAPPDATA%\QuantEngine\operator-auth\operators.sqlite3` to force the
first-run form; that can destroy the existing account and audit state. If the
administrator credentials are unavailable, stop and preserve the database for
a separately reviewed local recovery procedure.

If the status request is refused, the workstation API is not listening; start
from the repository root with `.\start_quantengine.ps1` and review the
startup console. If it returns HTTP 404, the running process has not enabled
the local first-run setup route; stop that process gracefully and launch with
`.\start_quantengine.ps1`. A failed sign-in does not create or reset an
administrator. This laptop flow does not require the separate
`paper_operator_admin.py` provisioning CLI or manual Windows SID variables.

For this laptop workflow, do not run `scripts/paper_operator_admin.py` to
bootstrap the first account or provision its directory. That CLI is for
explicit operator administration under a separately configured identity
policy; the local PAPER launcher and browser first-run form handle initial
setup without manual SID provisioning.

#### Existing administrator password unavailable

Use this only when setup status is `False` (an active administrator already
exists) and that account's password is unavailable. It adds a separate local
PAPER administrator; it does not reset, disable, or replace any existing
account or session. First stop QuantEngine gracefully with Ctrl+C in its
launcher window or `.\stop_quantengine.ps1` from the repository root. Then
open a second PowerShell window as the same Windows user and run:

```powershell
Set-Location -LiteralPath 'C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT'
python scripts/recover_local_paper_admin.py
```

Type the exact confirmation shown by the script, choose a new username, and
enter the new password at the hidden prompts. The utility refuses while the
launcher lock, recorded process, or either workstation port indicates an
active service. It verifies the existing LocalAppData database ACL and SQLite
integrity, then creates and verifies a uniquely named protected pre-change
backup in `%LOCALAPPDATA%\QuantEngine\operator-auth` before adding the new
administrator. The recovery event is recorded without attributing it to an
existing account. Start QuantEngine normally afterward and sign in with the
new account. If any precondition fails, preserve the auth database and review
the diagnostic; do not edit or delete SQLite files manually. This local
console procedure does not grant LIVE authority or enable any PAPER trading
operation.

### First-run workflow verification

On 2026-12-10, `python -B -m unittest
tests.test_local_first_run_setup_phase1 -v` passed 11 tests in 9.543 seconds
in the disposable checkout
`C:\Users\Admin\Projects\quantengine-saved-research-setups-validation-20261210-223000`
using Python 3.12.10. The group exercises one-time browser administrator
bootstrap and login, no-SID local auth-store creation, the admin CLI's import
behavior when invoked from outside the repository, setup health routing, and
graceful-stop hooks. It uses temporary authentication data and local test
servers/processes; it does not start the full QuantEngine PAPER application,
verify Windows browser behavior, or establish exchange connectivity.

On 2026-12-11, the same 11-test group was rerun in the disposable checkout
`C:\Users\Admin\Projects\quantengine-first-run-validation-20261211` using
`python -m unittest discover -s tests -p test_local_first_run_setup_phase1.py -v`
with Python 3.12.10; all 11 passed in 14.376 seconds. The dashboard local
readiness smoke also passed with Node v24.19.0. These confirm the browser
bootstrap and API login contract through tests, not the account state or
credentials in the owner's LocalAppData database.

Separately on 2026-12-10, the full PAPER application was started twice from
the authentic source tree with a disposable LocalAppData root and alternate
loopback ports 18788/18789. Dashboard and first-run API checks returned HTTP
200 for each launch. A preliminary relative-path invocation was safely refused
by the stop script because its command-line identity did not match the
absolute launcher path. After a prior Ctrl+C interaction, a matching nonce
request was issued to that isolated process and its listeners closed, but the
outer PTY returned code 1, so this is not counted as clean exit-code evidence.
The second launch used the absolute path; `stop_quantengine.ps1` reported a
clean shutdown, the process session exited with code 0, and both listeners
closed. The isolated run had no market-data profile or starting capital, so
strategy candles remained disabled and no trades were attempted.
This does not test stopping the owner's active instance, provider connectivity,
or crash/power-loss recovery. The full details are in [the local platform
status report](LOCAL_FIRST_DEVELOPMENT_PLATFORM_PHASE1.md).

Stop with Ctrl+C in the startup window or run `.\stop_quantengine.ps1` from a
second PowerShell window under the same Windows user. It requests graceful
shutdown and does not force-kill a process. Run `.\diagnose_quantengine.ps1`
for package availability, local listener and HTTP status, first-run API state,
runtime-source freshness, and a sanitized summary of saved next-launch public
market-data and virtual starting-capital profiles. It reports profile symbols
and configured candle age where available, but hides capital amounts. It does
not change either profile or stop the process. It also reports when monitored
files were modified after the active PAPER process started and a graceful
restart is needed. Secrets and profile parse details are not printed. This
default diagnostic does not verify installed dependency constraints. To run
that additional local check, use
`.\diagnose_quantengine.ps1 -FullDependencyAudit`; it invokes
`python -m pip check` and may take longer.

If a local diagnostic backtest is already running, graceful application
shutdown waits for that replay to finish and persist its terminal result before
the service exits. This can make stopping take longer for a large local dataset.
Closing or refreshing the browser does not cancel the replay. A forced process
termination is not a supported way to stop it; an interrupted job is reported
as `INTERRUPTED` on a later normal startup when its pending/running state was
persisted.

The application API binds to `127.0.0.1:8789`, accepts the dashboard origin on
`127.0.0.1:8788`, and uses a versioned authenticated interface. The browser
keeps the session token in page memory only and clears it on sign out or
reload. The API provides authenticated snapshots and a narrowly scoped
strategy-configuration capability for `PAPER_ADMIN`; strategy registration
and target selection require explicit confirmation and do not activate a
strategy. Economic PAPER operations, lifecycle resolution, and LIVE execution
remain unavailable. A narrowly scoped local-admin Delta credential workspace
is available, but its credentials are not used by PAPER execution and it does
not verify provider permissions or credential-authenticated access.
`PAPER_RESOLVER` remains read-only. See [the local strategy configuration
workflow](STRATEGY_CONFIG_LOCAL_OPERATOR_WORKFLOW.md) and [local exchange
connections](LOCAL_FIRST_EXCHANGE_CONNECTIONS_PHASE2.md).

## Data and strategy limitations

The current canonical runtime needs admitted closed candles before it can
process a strategy. The verified public socket implementation currently
requires a separately verified Global evidence bundle. The optional public
REST candle transport can be selected for the next launch in Market Data; it
uses no exchange credentials and stores raw and normalized candle journals
beneath the LocalAppData PAPER directory. Its local profile requires an
explicit operator-selected maximum age and is applied by the launcher before
the application imports `main.py`. The profile may also carry an explicit
Delta Global perpetual symbol list. Product selection and candle availability
do not establish contract economics; the separate verified-contract gate
continues to block entries when contract evidence is missing.

The runtime applies this tolerance before the strategy pipeline. The dashboard
reports the freshness-gate setting, rejected-candle count, subscription
counters, and local receipt time for the last closed-candle delivery. That
receipt time is not the provider candle's market timestamp. The REST feed does
not backfill missed intervals into strategy execution. A one-off unauthenticated
Global public-history probe retrieved rows, but did not verify the running
feed's admission, interval continuity, candle finality, or strategy eligibility.
See [PAPER Verified REST Candle Transport — Phase 2](PAPER_VERIFIED_REST_TRANSPORT_PHASE2.md)
for its opt-in and limitations. Do not substitute ticker prices or fabricated
candles. A launch that reports it is waiting for candles has not validated
strategy execution.

An existing strategy with no explicitly saved strategy-specific R:R target
remains blocked. This launcher does not infer or save a target. No simulated
trade, performance result, or trading edge is implied by application startup.

New PAPER entries also require a verified contract specification for every
instrument in the strategy's active runtime. Selecting the public REST candle
source does not verify instrument type, multiplier, tick size, or quantity
rules. If the runtime uses the explicitly labeled synthetic SPOT fallback,
the Strategy Center reports the contract as unavailable and refuses to arm
new entries. Dashboard, feed diagnostics, and existing-position management
remain available; do not treat synthetic sizing as venue-realistic. The
Strategy Center lists the affected symbol and the contract-verification reason
for each active runtime.

## Local state

The lifecycle store persists local PAPER activity beneath the LocalAppData
directory above. Back up that directory before deleting or moving it. Do not
edit SQLite records manually to resolve an unresolved lifecycle state.

The standard `start_quantengine.ps1` launcher enables the loopback workstation
API and initializes the per-user operator database in local-development mode.
On first use, create the administrator through the browser form. No separate
operator database command or manual SID provisioning is required. Unresolved
lifecycle records remain blocked; the dashboard cannot resolve them.

## Offline local-state backup and laptop restore

Use the local data utility while QuantEngine is stopped. It takes the same
per-user instance lock as the launcher and refuses to run while the application
is active. Create a new archive path for each backup; existing files are never
overwritten:

```powershell
$archive = Join-Path $env:USERPROFILE ("Documents\quantengine-paper-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".qebak")
python scripts/local_platform_data.py backup $archive
python scripts/local_platform_data.py verify $archive
Write-Host "Verified backup: $archive"
```

The archive includes PAPER lifecycle databases and journals, local diagnostic
backtest history, and saved next-launch market-data and per-instrument
starting-capital profiles. The capital profile remains configuration for
future account creation; an already-restored lifecycle account stays
authoritative. SQLite files are copied with SQLite's backup API and checked
with `integrity_check`. Profile files are validated before export and after
extraction. The archive records SHA-256 digests and can be verified before
transfer.

To restore on a prepared laptop, copy the archive there and restore it before
the first QuantEngine startup:

```powershell
python scripts/local_platform_data.py verify "$env:USERPROFILE\Downloads\quantengine-paper.qebak"
python scripts/local_platform_data.py restore "$env:USERPROFILE\Downloads\quantengine-paper.qebak"
```

Restore only installs into absent destinations or accepts data that is already
byte-identical to the archive. It never merges or overwrites different PAPER
or research state. If interrupted, the restore marker blocks application
startup; rerun restore with the same archive to finish. Do not remove the
marker or staging data manually. Resolve a conflicting destination separately
instead of deleting records to make restore succeed.

The archive deliberately excludes the operator-auth database and sessions,
the DPAPI/machine-bound exchange credential vault, repository-local strategy
policy configuration, source datasets, and frozen research artifacts. Create a
new local administrator through the browser on the destination laptop. Do not
copy Windows ACLs or encrypted credentials between machines. Strategy-specific
targets are not inferred or migrated by this utility; the active policy must be
reviewed through the existing Strategy Center workflow. Inspect the restored
starting-capital profile on the destination laptop before startup; it applies
only to new accounts without restored lifecycle state and does not reseed an
existing balance. This backup is consistent per stopped store, but it does not
claim a transaction across the separate PAPER, research, and profile stores or
establish crash/power-loss durability.

## Non-development Windows operator-auth deployment

Outside the local development launcher, the Windows operator-auth database
requires explicit deployment identity configuration before it can be opened:

- `PAPER_OPERATOR_AUTH_OWNER_SID` identifies the Windows account that owns and
  provisions the protected database directory.
- `PAPER_OPERATOR_AUTH_ALLOWED_SIDS` is a semicolon-separated list of Windows
  process SIDs allowed to run the local operator-auth service.

Supply these values through the Windows service or process environment under
the machine administrator's deployment procedure. Do not paste SID values
into source control, a dashboard, or a public deployment. The owner receives
directory administration rights; runtime SIDs receive database and SQLite
sidecar access without ACL or ownership modification rights. The running
process SID must be in the allowed list. Provision the directory with
`scripts/paper_operator_admin.py --db <absolute-local-path> provision-directory`
under the configured owner identity, then run the account bootstrap under an
authorized runtime identity. Existing directory ACLs are rejected rather than
rewritten. This configuration does not enable the dashboard or expose the
operator-auth database over a network.

## Verification boundary

This launcher is a local convenience and mode-isolation boundary. It does not
establish end-to-end verified market-data delivery, Windows ACL correctness,
restart/crash durability, a complete PAPER mutation facade, profitability,
production readiness, or live execution safety.

## Explicit starting capital for new PAPER accounts

The local launcher keeps the runtime's separate per-instrument account model.
There is no shared balance. After signing in as the local PAPER administrator,
open **PAPER Account** and enter a positive starting virtual-capital amount
for each active canonical instrument ID. There is no preselected amount. The
server validates and audits each setting and stores the local profile under
`%LOCALAPPDATA%\QuantEngine\local-platform\paper-account-profile.json`.

The setting applies only at the next launcher start when that instrument has
no persisted lifecycle account. Saving it does not change the running account.
If lifecycle state already exists, the server refuses to reseed it; its saved
balance remains authoritative. After saving, stop QuantEngine gracefully and
start it again. Each active PAPER instrument must have an explicit seed or a
restored lifecycle account before new entries can be armed. Until then, the
dashboard retains feed diagnostics, but strategy candle processing for a new
unseeded account and new entry arming are blocked. A restored open position
continues normal management. Per-instrument values are not a shared or
centrally allocated capital balance and must not be summed.

This profile does not change strategy policy, activate a strategy, alter a
persisted balance, or authorize live trading. Existing lifecycle persistence
and restart guarantees remain subject to the limitations above.

The PAPER Account workspace also compares each active instrument runtime's
current account fields with the account state from its last committed lifecycle
checkpoint. `MATCH` means those two snapshots agree at the time of the read;
`MISMATCH` identifies the differing fields, and `NOT_PERSISTED` means no
completed-candle checkpoint exists yet. This is a per-instrument diagnostic,
not a shared capital ledger, reservation ledger, broker reconciliation, or
crash-durability guarantee.

## Local first-run launcher validation — 2026-12-15

The focused first-run setup suite passed 13 tests on Windows with Python
3.12.10 using `PYTHONPATH=.; python -B tests/test_local_first_run_setup_phase1.py`
(13.009 seconds). It covers browser bootstrap and subsequent login, one-time
setup, automatic local-development auth-store provisioning without manual SID
environment variables, PAPER-only startup guards, health-route checks, and
the operator-admin script importing successfully when launched from a working
directory outside the repository. The test uses temporary authentication
stores and does not start the trading application or connect to an exchange.

This is focused test evidence, not a full one-command startup on the operator's
laptop. To start that local process, use the **Daily startup** PowerShell
command above and keep its window open; the launcher waits for both local HTTP
health checks before opening the dashboard.
