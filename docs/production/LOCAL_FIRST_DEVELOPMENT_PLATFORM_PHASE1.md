# Local-First Development Platform — Phase 1 Status



**Date:** 2026-12-01  

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.



## Scope completed



Phase 1 delivers a one-command local PAPER startup path and a browser-based,

one-time administrator setup flow. It reuses the existing PAPER runtime,

workstation APIs, operator roles, strategy registry and policy manager. It is

not a replacement or demo application.



Run `.\start_quantengine.ps1` from the repository root. The PowerShell

launcher locates its repository root, requires Python 3.12, creates the pinned

virtual environment under `%LOCALAPPDATA%\QuantEngine\venv` only when absent,

checks required imports and installed dependency consistency, refuses already

occupied local service ports, starts `scripts/run_local_paper.py`, waits for

HTTP 200 from the dashboard page and local first-run API health endpoint, and opens the dashboard. It remains attached to the

application process. `.\stop_quantengine.ps1` requests the runtime's normal

interrupt/shutdown path through a per-user nonce record and never force-kills

the process. `.\diagnose_quantengine.ps1` reports local service, runtime,

and dependency state without printing environment secret values.



The runner holds a per-user process lock, writes only temporary instance

control metadata under `%LOCALAPPDATA%\QuantEngine\local-platform`, and

accepts a stop request only when its per-process nonce matches. Its Python

`finally` path releases the lock and removes its own instance record.



## First-run authentication



The standard local launcher enables a separate local-development auth mode and

places the operator database at

`%LOCALAPPDATA%\QuantEngine\operator-auth\operators.sqlite3`. On Windows,

the first local launch provisions a protected database directory for the

current Windows process identity; the operator does not manually enter SID

values or run the account CLI. Existing directories are verified and are

never silently rewritten. On non-Windows systems, the existing auth store

creates the local directory and restricts the database file permissions.



The first-run dashboard shows an explicit form to create one administrator.

There is no default account. The form requires a user-chosen password of at

least 12 UTF-8 bytes and a confirmation checkbox. Passwords use the existing

scrypt verifier; the session token is returned once, stored hashed in SQLite,

kept in browser memory only, and cleared on reload or sign-out. A SQLite

transaction allows only the first account bootstrap. Setup status and setup

submission exist only when the explicit local-development flag is enabled;

production continues to use the existing explicit Windows SID policy. Local

setup additionally refuses any process not configured as PAPER-only and

refuses a non-dry-run engine.



The first-run API is bound to `127.0.0.1:8789`, requires the exact dashboard

origin for state-changing requests, and is served by the existing workstation

API. It grants the existing `PAPER_ADMIN` configuration permissions and does

not add order, account, lifecycle-resolution, credential, or LIVE operations.



## Operator workflow



1. Open PowerShell in the repository folder.

2. Run `.\start_quantengine.ps1`.

3. On first launch, create the local administrator in the dashboard; later,

   sign in with that account.

4. Use Strategy Lab only for the existing explicit configuration workflow.

   Strategy registration remains `CONFIGURATION_REQUIRED`; this phase does

   not activate a strategy or select its R:R target.

5. Close the browser whenever desired; the backend remains running in the

   PowerShell session.

6. Stop with Ctrl+C in that session or run `.\stop_quantengine.ps1` from

   another PowerShell window under the same Windows user.



## Verification evidence



Validation used the disposable copy

`C:\Users\Admin\Projects\quantengine-local-platform-validation-20261201`,

which has no Git metadata and is separate from the authentic checkout. The

focused local first-run and strategy-configuration groups ran with Python

3.12.10 using `python -B -m unittest

tests.test_local_first_run_setup_phase1

tests.test_strategy_configuration_workstation_api -v`: 10 tests passed, 0

failed, in 13.493 seconds. The tests covered one-time setup, password and

confirmation validation, local profile database provisioning without manual

SIDs, refusal under LIVE settings, a separate-process duplicate-start lock,

nonce-matched stop interruption and cleanup, and existing configuration-only

strategy policy behavior.



The three PowerShell scripts were parsed without syntax errors, and the

Python launcher, local control helper, API and auth modules were AST-parsed.

A separate dummy-process integration check exercised `stop_quantengine.ps1`

and observed its graceful stop request and normal dummy-process exit. At the

time of the initial implementation, the QuantEngine application itself had

not been launched. The owner subsequently started the local PAPER workstation

on the laptop; the separately dated observation below supersedes that initial

implementation-time limitation for process startup and dashboard reachability.

Actual application shutdown/restart and data-feed admission remain unverified.



## Owner laptop launch observation — 2026-12-10



The owner-provided PowerShell/browser screenshots show `scripts/run_local_paper.py`

starting the existing application in PAPER mode, with LIVE blocked and the

workstation URL printed. The screenshots also show the browser dashboard and

the sign-in form. They are user-provided runtime evidence, not a controlled

test of all startup or shutdown paths. In the screenshot sequence, an earlier

attempt to run the admin helper failed with `ModuleNotFoundError: core`; the

current `scripts/paper_operator_admin.py` adds the repository root to

`sys.path`, and the read-only `--help` command subsequently exited 0. The

laptop run guide directs normal first-run setup through the browser and does

not require that helper or manual SID provisioning.



Independent read-only checks against the currently running local instance

returned HTTP 200 for `http://127.0.0.1:8788/dashboard` and

`initial_admin_required=False` from

`/api/workstation/v1/setup/status`. The local operator database and PAPER

lifecycle directory exist. The next-launch market-data profile and PAPER

account-capital profile do not exist under `%LOCALAPPDATA%\QuantEngine` at

the time of inspection. Therefore these checks establish dashboard

availability and that first-admin bootstrap is no longer pending; they do

not establish a configured market feed, explicit starting capital, strategy

readiness, candle admission, trade execution, or graceful application stop.

The existing PAPER process was left running and was not restarted.



Fresh test evidence from the authentic worktree: using the local Python 3.12

environment, `python -B -m unittest tests.test_paper_main_runtime -v` ran 9

tests and passed all 9 in 2.768 seconds. The helper now creates an explicitly

registered `PAPER_READY` strategy and policy using temporary test storage;

this avoids relying on the operator's saved policy and preserves the runtime's

fail-closed policy-capture gate. This test verifies the isolated runtime

builder/candle routing, not the owner's live feed or full workstation

behavior.



An isolated full-application lifecycle check was then run on 2026-12-10 from

the authentic source tree using Python 3.12.10, a disposable

`LOCALAPPDATA` root at

`C:\Users\Admin\AppData\Local\Temp\QuantEngine-local-paper-integration-20261210`,

and alternate loopback ports 18788/18789. The application started twice with

the same isolated state root. Each start returned HTTP 200 for the dashboard

and the first-run setup endpoint. The first test invocation used a relative

script path; the stop script correctly refused to signal it because the

recorded process did not match its required absolute launcher path. After a

prior Ctrl+C interaction, the isolated process identity was verified and a

matching nonce stop request was issued; the process and both listeners then

stopped. The outer PTY session reported exit code 1, so that first cycle is

not treated as clean exit-code evidence. The second launch used the absolute

script path, matching the PowerShell launcher; `stop_quantengine.ps1` reported

clean shutdown, the process session exited with code 0, and both listeners

closed.



Both isolated starts printed PAPER mode, LIVE blocked, verified candle

transport disabled, and starting capital unconfigured. No strategy candle

feed or trade execution was admitted. This validates application startup,

loopback service availability, restart, and the normal local stop path in an

isolated data root. It does not test stopping the owner's current process,

provider connectivity, data admission, strategy readiness, an authenticated

session, trades, OS-crash recovery, or power-loss durability. The owner's

separate instance remained running on ports 8788/8789 and was not restarted.



## Master-platform acceptance status



| Capability | Current status | Evidence boundary |

|---|---|---|

| One-command local PAPER startup | Implemented; owner launched it on the laptop; current source entrypoint isolated-startup check passed | Dashboard and application API returned HTTP 200 on alternate loopback ports; first-run admin remained required; official graceful stop succeeded; feed and strategy readiness not established |

| Browser first-run login | Implemented; browser form reached and an administrator is now configured | User-provided browser screenshot plus `initial_admin_required=False`; credentials were not inspected |

| One-command graceful stop | Implemented; actual isolated PAPER process stopped through the official script and restarted | Stop succeeds for the matching absolute launcher path; the owner's current instance was left running; crash durability remains untested |

| Dashboard/backend snapshots | Existing integration retained | Existing source/test scope only |

| Operations lifecycle health | Dashboard exposes engine state, control-loop liveness, bounded known worker/subscription status, and error-presence signals | Read-only known-component inventory; it is not complete worker coverage and does not certify feed freshness, successful processing, or strategy readiness |

| Command Center local setup checklist | Implemented as an authenticated read-only summary of market-data profile, observed feed evidence, per-instrument capital profile, and the built-in strategy entry preflight | Links to existing workspaces; does not save settings, arm entries, certify data, or imply trade readiness |

| Strategy configuration | Existing explicit admin-only path retained | Registration/target saves remain operator actions |

| Exchange credential workspace | Limited local Delta credential profile added in Phase 2 | Authenticated local administrator only; credentials remain outside the PAPER execution engine and provider permissions are unverified |

| Browser diagnostic backtesting | Single replay and rolling walk-forward fold diagnostics are implemented for one local-cache job at a time | Authenticated local PAPER administrator; requires an existing explicitly saved strategy policy; overlapping folds remain separate and are not pooled as unique performance; source remains unverified; not OOS evidence |

| Saved diagnostic research setups | Implemented as local version-bound presets | Separate authenticated save/run/delete confirmations; refuses strategy or policy drift; does not alter strategy configuration or combine results |

| Verified real market-data setup | Public Delta REST catalog and candle reads were verified once through the existing adapter, but the observed laptop profile remains `DISABLED` | A disposable read-only probe confirmed an operational BTCUSDT product and 47 valid, aligned, unique, contiguous 1-minute OHLCV rows; no runtime subscription or strategy candle admission was enabled, and continuing freshness remains unverified |

| PAPER strategy evaluation | Implemented for the currently wired strategy | Admin-only start/stop is process-local; flat runtimes keep market/structure updates running but skip strategy decision/admission stages while stopped; restart starts stopped |

| PAPER new-entry authorization | Implemented, bounded and separate from evaluation | Admin must separately arm entries after evaluation starts; arm requires explicit policy, capital, contract and strategy-scope checks; stop evaluation disarms entries |

| Complete PAPER account/order controls | Not implemented | Economic mutation routes remain unavailable |

| Persisted PAPER realized-balance chart | Implemented in the PAPER Account read model | One chart per instrument from integrity-checked realized-capital ledger snapshots; excludes unrealized P&L and all cross-instrument aggregation; partial migration baselines and bounded/truncated pages remain labeled |

| Diagnostic experiment history and confirmatory OOS workflows | Hash-bound single and rolling-fold diagnostic jobs/results, comparison and JSON/CSV detail export are implemented; a dedicated confirmatory experiment registry and OOS certification are not implemented | Fold diagnostics preserve overlap and gaps but do not establish outcome independence, fully pinned reproducibility, OOS independence, or evidence of an edge |

| Backup, restore and laptop portability | Implemented limited offline archive/restore | PAPER lifecycle state, local diagnostic backtest history, next-launch market-data and capital profiles; authentication, machine-bound credentials, strategy policy configuration and source datasets are excluded |

| LIVE execution | Prohibited | No broker route enabled or exercised |



The work is a Phase 1 increment, not completion of the full platform

acceptance criteria. It does not establish verified exchange connectivity,

market-data correctness, profitability, restart durability, or LIVE safety.



Phase 2 adds a local-only Delta credential profile and a public product-catalog

reachability check. It does not authenticate the saved key, verify provider

permissions, configure a feed, or pass credentials to any PAPER execution

component. See [Local exchange connections — Phase 2](LOCAL_FIRST_EXCHANGE_CONNECTIONS_PHASE2.md).



The local diagnostic backtest increment is documented in

[Local diagnostic backtests](LOCAL_DIAGNOSTIC_BACKTEST.md). It reads only

hash-matched `gate-a-raw-v1` files from the repository's fixed

`data/history` directory and runs the canonical `Backtester` in a separate

in-memory PAPER simulation. It writes bounded job summaries under the current

user's `%LOCALAPPDATA%\QuantEngine\research\backtests`; it does not write

candles, trade state, policy state, OOS artifacts, or runtime account data.

Research Lab also supports named local replay setups. They pin the executable

strategy version, policy version and selected target alongside the dataset hash

and date window; a later policy or strategy change blocks reuse until the

operator explicitly saves a reviewed setup. These remain diagnostic presets,

not a confirmatory experiment registry.



## Changed implementation files



- `start_quantengine.ps1`

- `stop_quantengine.ps1`

- `diagnose_quantengine.ps1`

- `scripts/run_local_paper.py`

- `core/local_platform_control.py`

- `core/monitoring/workstation_application_api.py`

- `core/monitoring/dashboard.html`

- `core/paper_trading/operator_auth.py`

- `config/settings.py`

- `tests/test_local_first_run_setup_phase1.py`

- `docs/production/LOCAL_PAPER_LAPTOP_RUN_GUIDE.md`

- `docs/production/LOCAL_FIRST_DEVELOPMENT_PLATFORM_PHASE1.md`



No strategy behavior, selected target, production cost, frozen research

artifact, historical identity pin, broker route, or credential was changed.

No commit or push was made.



## Market Intelligence candle chart — 2026-12-01



Market Intelligence now charts the existing bounded `processed_closed_candles`

runtime snapshot and keeps the exact-value table. The renderer is read-only,

filters malformed OHLC rows, and caps each chart at 120 bars. This is a

volatile display of candles processed by the PAPER runtime; it does not prove

source authenticity, complete intervals, exchange-session correctness, or a

trading edge. No new data provider or execution path was added.



## Local market-data startup profile — 2026-12-02



Data Centre now exposes the saved local PAPER startup transport profile. It

defaults to disabled; a local administrator can explicitly select Delta public

REST candles and supply a finite, non-negative maximum candle age. The profile

is stored under `%LOCALAPPDATA%\QuantEngine\local-platform`, contains no

credentials, and applies only at the next local launcher start. The launcher

clears inherited transport-selection variables before applying the profile,

so shell state cannot override the saved choice. A malformed profile fails

startup instead of being silently replaced by defaults. The UI reports only

configuration state; it does not establish provider authenticity, connection

health, candle completeness, or that a strategy has been activated.



Focused tests ran in the disposable validation copy

`C:\Users\Admin\Projects\quantengine-local-profile-validation-20261202`:

`python -B -m unittest tests.test_local_market_data_profile_phase1

tests.test_workstation_application_api_phase1.TestWorkstationApplicationApi.test_local_market_data_profile_is_admin_only_and_next_launch_only -v`

passed 7 tests. The dashboard security and candle-chart Node smoke tests also

passed. An earlier broader API command in the selective copy had one unrelated

archive-fixture error because the copy did not include that research archive;

the profile tests passed in the focused rerun. The application and browser were

not launched, and no provider request was made.



The chart smoke test and dashboard JavaScript parser are recorded in

`LOCAL_PAPER_WORKSTATION_UI_UPGRADE.md`. Validation was performed in the

disposable local-platform checkout. No live application or browser session was

started for this change.



## Diagnostic backtest trade reports — 2026-12-02



Completed canonical local-cache replays now retain a separate bounded result

artifact linked to the job ID. It contains closed-trade rows with booked costs,

realized-equity points, and the summary metrics. The Research Lab can load the

authorized result, render the completed-trade equity and derived drawdown, and

export the trade rows as a local CSV. The result endpoint requires the existing

`research.read` permission; read-only resolvers remain denied. The report

artifact is limited to 64 MiB, hash-checked against the job record on read, and

pruned with the existing 100-job history retention. The raw source candles are

not duplicated into the report.



This improves local inspection only. Jobs remain

`DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE`; realized-trade curves exclude open

positions and do not establish source authenticity, OOS independence, or an

edge. Focused service and API tests ran in the disposable validation copy with

Python 3.12.10: 10 tests passed, 0 failed. Dashboard security and candle-chart

smoke checks passed. Neither the application nor an exchange provider was

started or contacted.



## Saved diagnostic run comparison — 2026-12-02



Research Lab can select exactly two completed saved job summaries and show

common finite numeric metrics with the B-minus-A difference. It keeps each

run as a separate diagnostic and does not pool trade counts, P&L, exposures,

equity curves, or drawdown. The comparison issues no replay request and

remains `DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE`; it establishes neither OOS

independence nor a trading edge. The isolated dashboard comparison,

security-audit, and candle-chart smoke checks passed under Node.js 24.19.0.

No local PAPER runtime, browser session, or exchange provider was started.



## PAPER Account snapshot detail — 2026-12-02



The PAPER Account workspace now presents the detached runtime balance/equity

rows alongside current open-position snapshots, completed runtime trade rows,

order-intent history, and recent lifecycle/audit activity. It labels the

orders as intents rather than exchange fills and retains the explicit

`UNAVAILABLE` state for an authoritative append-only virtual-capital ledger

and reservation reconciliation. This is a read-only presentation of existing

monitoring snapshots; it does not add capital controls, mutate PAPER state, or

establish exact-once financial reconciliation. The isolated

`dashboard_paper_account_smoke.js` test passed. No application, browser, or

exchange connection was started.



## Explicit PAPER new-entry authorization — 2026-12-01



Strategy Lab now offers authenticated, confirmed arm/disarm controls for new

PAPER entries for a strategy already wired into an active PAPER runtime. The

shared `PaperEntryGate` is process-local and starts disarmed on every restart.

The lifecycle coordinator records disarmed pending intents as `REJECTED` with

`PAPER_ENTRIES_DISARMED`; simulator position management still runs afterward,

so open positions retain their existing stop/target handling. Arming requires

a registered definition, an explicit valid strategy policy, matching runtime

symbol/timeframe scope, and no halted lifecycle. An arm action moves the

registered definition to `PAPER_READY` through the existing audited manager

transitions, then arms only the in-process entry gate. It creates no order and

does not dynamically select a strategy implementation.



This is narrower than start/stop of signal computation: signals continue to be

evaluated for diagnostics and position management. Dynamic strategy dispatch,

direct PAPER account/order operations, and laptop runtime validation remain

incomplete. Focused regression evidence is recorded in the platform work log.



## PAPER market-data gate diagnostics — 2026-12-01



The Data Centre now exposes a detached view of up to 50 recent in-memory

`PaperDataGateDecision` records per active instrument. The source decision has

no timestamp, so the view labels recency only by retained order and makes no

source-authenticity or candle-continuity claim. Gate admission semantics are

unchanged. The focused bounded/detached read-model test and dashboard smoke

checks are documented in `LOCAL_PAPER_WORKSTATION_CONTRACT.md` and verified

in a disposable checkout; no live application was started.



## Operator audit integration — 2026-12-01



Audit & Evidence displays the existing sanitized operator-auth event metadata

endpoint for sessions granted `security.read`. The dashboard avoids requesting

it for other roles, omits event detail JSON, and caps the view at 100 recent

events. The capability map shows it as limited and role-dependent. Existing

endpoint authorization is unchanged. Focused isolated validation is recorded

in `LOCAL_PAPER_WORKSTATION_UI_UPGRADE.md`; no application or browser was

launched.



## Workstation capability map integration — 2026-12-01



The authenticated local-development overview now reports **Local diagnostic

backtests** as `IMPLEMENTED_LIMITED` only when the diagnostic service is wired

for the local-development profile. Its data readiness remains `UNVERIFIED`;

the capability description states that local-cache metrics do not establish

source authenticity, OOS independence, or an edge. The separate **Historical

research results** capability remains `PLANNED` because a confirmatory

experiment registry and OOS result service are still absent. A limited rolling

walk-forward diagnostic was added later; it is not a confirmatory research

workflow and does not change this capability classification.



Validation ran in the disposable checkout

`C:\Users\Admin\Projects\quantengine-local-platform-validation-20261201`

with Python 3.12.10:



```text

python -B -m unittest tests.test_paper_workstation_readonly tests.test_workstation_application_api_phase1 -v

Ran 25 tests in 24.888s — OK

```



The first attempt had two assertion mismatches in the new test: the correct

readiness label is `UNVERIFIED`, not `UNSUPPORTED`. The assertions were

corrected and the same bounded group then passed. No tests ran in the authentic

checkout. Canonical strict manifest verification passed with 2,852 entries.

Global `git diff --check` still reports pre-existing trailing whitespace in

`core/live/broker_engine.py`, `core/paper_trading/paper_trading_engine.py`,

and `core/runtime/realtime_engine.py`; added lines in the files for this update

have no whitespace errors. The Phase 33 artifact hash and

`config/risk_settings.py` hash remain equal to the pre-edit preservation

snapshot values.



## Workstation Account & Permissions and unified Market Data workspace — 2026-12-02



The dashboard exposes the authenticated session's server-reported operator

identity, application/source roles, environment, expiry, and permission

catalog in an **Account & Permissions** workspace. Grant/deny state is rendered

from the `/permissions` response; the browser does not calculate or change

authorization. The only action on this page is the existing audited sign-out

and session-revocation path. Operator or role administration and economic

permissions remain unavailable.



The 13-workspace layout now matches the local platform map: Command Center,

Trading Terminal, PAPER Account, Market Data, Strategy Center, Research Lab,

Analytics, Risk Management, Audit & Evidence, Operations, Exchange

Connections, Account & Permissions, and Capability Map. The prior Market

Intelligence charts/snapshots and Data Centre feed/configuration/diagnostic

panels are presented together under **Market Data** so both existing read

surfaces remain available without duplicating separate navigation entries.

No backend permission, strategy behavior, capital state, or live-execution

path was changed by this workspace integration.



## Offline local-state archive and restore — 2026-12-02



The local utility `scripts/local_platform_data.py` provides explicit

`backup`, `verify`, and `restore` commands for local PAPER lifecycle stores

and journals, diagnostic backtest history, and the local next-launch

market-data profile. It shares the local process lock, snapshots SQLite files

through SQLite's backup API, writes a SHA-256 manifest, refuses archive

overwrite, validates archive paths and member hashes, and checks SQLite

integrity before accepting data. Restore refuses different existing state and

uses a durable pending marker; `scripts/run_local_paper.py` blocks startup until

the same archive is rerun to finish an interrupted restore. No store is merged

or replaced with conflicting state.



This is limited per-store portability, not a transaction across all stores.

Operator-auth sessions and password verifiers, DPAPI/machine-bound Delta

credentials, repository-local strategy policy, source datasets, and frozen

research artifacts remain outside the archive. A destination laptop must

bootstrap its own operator administrator and must not inherit Windows ACLs or

encrypted credentials. Strategy targets are never inferred by restore.

OS-crash/power-loss durability and end-to-end application recovery remain

unestablished.



### Offline backup/restore validation evidence



Validation was run in the disposable copy

`C:\Users\Admin\Projects\quantengine-local-backup-validation-20261202-192000`

with Python 3.12.10, not in the authentic worktree. Command:



```powershell

python -B -m unittest tests.test_local_platform_backup -v

```



Result: exit code 0; 6 tests passed, 0 failed, in 3.406 seconds. The tests

covered archive creation/verification and sensitive-path exclusion, refusal

to overwrite conflicting state, cross-process lock exclusion, interrupted

restore blocking startup and idempotent completion, startup refusal in the

local runner, and member-hash tampering. A separate disposable CLI check

exercised `backup`, `verify`, and `restore` with synthetic files and a

temporary data root. No real LocalAppData data, operator database, lifecycle

database, credential vault, or running engine was opened or migrated.



These are focused local-utility tests only. They do not establish atomicity

across stores, OS-crash/power-loss durability, deployment-wide recovery, or

the correctness of application-level PAPER trading. The global repository

suite was not run as part of this backup/restore validation.



The Capability Map identifies this utility as implemented but unavailable

while the engine is running. The Operations workspace displays the same

offline-only boundary and the CLI entry point; it does not invoke backup or

restore from the live workstation.



The canonical manifest generator wrote `BUILD_MANIFEST.sha256`; strict

verification passed with 2,863 entries and zero problems. Local Markdown

link validation for the two changed guides checked 6 links with zero broken

targets. `git diff --check -- BUILD_MANIFEST.sha256` passed. Repository-wide

`git diff --check` remains nonzero because of pre-existing trailing-whitespace

diagnostics in `core/live/broker_engine.py`,

`core/paper_trading/paper_trading_engine.py`, and

`core/runtime/realtime_engine.py`; no unrelated source file was reformatted.



## Local runner integration verification and corrections — 2026-12-02



An isolated application startup check found that the PowerShell launcher's

application-API health probe used `/setup/status`, while the existing

workstation API routes are prefixed by `/api/workstation/v1`. The probe now

uses `http://127.0.0.1:8789/api/workstation/v1/setup/status`; a focused

regression test ties the launcher's configured path to the API's `API_PREFIX`.



The same check found the nonce stop request could be consumed while the PAPER

service remained blocked waiting on the lifecycle event, leaving its local

HTTP listeners running. The local runner now registers its nonce-validated

stop event with the monitoring service. The service's main thread calls the

existing `EngineLifecycle.stop()` path when that event is set, then performs

the existing HTTP and runtime cleanup. This does not add a remote control

route or change PAPER execution behavior.



The focused suite ran in the disposable checkout

`C:\Users\Admin\Projects\quantengine-startup-smoke-20261202` with Python

3.12.10:



```powershell

python -B -m unittest tests.test_local_first_run_setup_phase1 -v

```



Result: exit code 0; 10 tests passed, 0 failed, in 10.165 seconds. The suite

includes the health-route regression and nonce-driven service lifecycle stop.

After the integration corrections, the combined startup/auth, local backup,

market-profile, and workstation API regression command

`python -B -m unittest tests.test_local_first_run_setup_phase1 tests.test_local_platform_backup tests.test_local_market_data_profile_phase1 tests.test_workstation_application_api_phase1 -v`

also passed in the disposable checkout: exit code 0; 32 tests passed, 0

failed, in 46.628 seconds.



A subsequent isolated application smoke run used a fresh temporary

`LOCALAPPDATA`, an absent (therefore disabled) market-data profile, and no

exchange or broker credential variables. `/dashboard` and

`/api/workstation/v1/setup/status` both returned HTTP 200, and the setup API

reported `initial_admin_required=true`. Running the disposable checkout's

`stop_quantengine.ps1` returned exit code 0 with “QuantEngine stopped

cleanly”; the Python runner exited 0. No Delta connection, exchange request,

browser interaction, or live route was exercised. The one-time venv bootstrap

path in `start_quantengine.ps1` was not executed; this smoke test exercised

the runner, local HTTP endpoints, health-check target, and stop script without

installing packages.



As an additional offline regression check, the disposable checkout ran

`python -B -m unittest tests.test_exchange_workstation_phase2 tests.test_verified_rest_candle_transport_phase2 -v`:

exit code 0; 26 tests passed, 0 failed, in 28.259 seconds. Those tests inject

the public-candle client and transport history source; they do not send a

request to Delta or verify current provider connectivity.



## Verified PAPER contract admission — 2026-12-09



The explicit-symbol fallback in `core/runtime/paper_main.py` supplies clearly

tagged synthetic SPOT contract precision when provider contract discovery is

unavailable. Although `contract_spec_from_instrument` correctly refuses to

derive a verified settlement contract from this metadata, the workstation's

authenticated PAPER entry-arm action previously checked strategy scope and

policy without checking the runtime's contract evidence. That left a path to

arm new PAPER entries using synthetic sizing metadata.



The local PAPER arm path now requires a verified contract specification for

every active runtime belonging to the strategy. The API reports contract

readiness and refuses arming if evidence is missing. The PAPER lifecycle

coordinator repeats the check immediately before route authorization and

terminalizes the known no-fill order as

`PAPER_VERIFIED_CONTRACT_UNAVAILABLE`; this prevents direct in-process gate

arming from bypassing the admission preflight. The dashboard shows the

readiness state and disables the arm button when any matching instrument is

unverified. Disarm remains available. Existing-position management is not

changed.



This contract-metadata gate is distinct from candle freshness, source

authenticity, fee verification, and strategy policy. It does not establish

that a provider is authentic, that candle history is complete, that costs

match venue economics, or that any strategy has an edge. Synthetic contract

fallback remains available for non-entry diagnostics and is explicitly

unverified. This change was not exercised against a provider or broker.



The Strategy Center's entry-control status also returns the symbol, canonical

instrument ID, and contract-factory refusal reason for every matching runtime.

This distinguishes unavailable venue evidence from an unavailable runtime;

it does not reinterpret any provider field or permit operator override of the

verified-contract gate.



The provider-backed universe is not yet a verified-contract source either.

`data/delta/product_normalizer.py::DeltaProductNormalizer.normalize` maps

catalog `contract_value` into the legacy `Instrument.quantity_step` and keeps

`raw_contract_type`, but does not provide the `verified_contract_kind`,

`verified_contract_multiplier`, `verified_venue_source`, or

`verified_venue_verified_at` fields required by

`core/risk/contract_spec_factory.py::contract_spec_from_instrument`. The

captured `data/fixtures/delta/observed_global_products_public_20260923.json`

identifies itself as parser/ingestion evidence and says it is never wired into

sizing or execution. It is not current provider evidence and cannot authorize

PAPER entries. Consequently, switching `UNIVERSE=provider` does not by itself

make a runtime eligible for entry arming. A future mapping needs an explicit

settlement/quantity contract and evidence-provenance contract; none is inferred

here.



The [Delta Global Products API schema](https://docs-global.delta.exchange/)

describes `contract_value` as contract notional (spot price multiplied by

contract amount) and separately exposes fields such as `notional_type`,

`contract_unit_currency`, `settling_asset`, and `is_quanto`. It does not define

`contract_value` as the minimum order quantity increment. The current

normalizer nevertheless copies this field into the legacy `Instrument`

`quantity_step`; that legacy value must not be treated as a verified quantity

step. The active PAPER entry gate still requires separately marked verified

contract kind and multiplier evidence, and the API/coordinator checks block

entry when that contract specification is absent. This preserves the fail

closed entry boundary, but it does not validate every non-entry legacy consumer

of `Instrument.quantity_step`; provider mapping remains unresolved.



An offline characterization in the disposable checkout passed a synthetic

Delta-shaped row (`contract_value=0.001`) through the actual normalizer and

contract factory. The legacy `quantity_step` was `0.001`, but no verified spec

was returned; the reason was `contract kind and multiplier require external

venue verification evidence`. This confirms that the value alone does not

satisfy the entry contract gate. It does not prove behavior for a live provider

response or validate non-entry consumers, and no provider request was made.



Focused regression validation ran in the disposable copy

`C:\Users\Admin\Projects\quantengine-contract-admission-validation-20261209`

using the source tree's current manifest. The command

`python -m pytest tests/test_strategy_configuration_workstation_api.py tests/test_paper_runtime_h3_lifecycle.py -q`

completed with exit code 0: 23 tests passed, 0 failed, and 6 subtests passed

in 38.44 seconds (49.117 seconds measured by the PowerShell wrapper). The

pytest session guard reported 2,863 covered files, no start problems, no

restores, and no files added by tests. Tests cover authenticated arm refusal

for an unverified instrument and coordinator refusal before simulator routing.

The full canonical suite and any provider-connected test were not run.



## Persisted closed PAPER trade history — 2026-12-09



The authenticated PAPER Account workspace also shows closed-trade snapshots

returned by each active runtime's read-only lifecycle-store view. The lifecycle

store's normal integrity and recovery validation runs before these rows are

exposed; an unavailable or inconsistent runtime is reported with a type-only

diagnostic. Persisted rows are shown separately from the runtime registry's

completed trades and are not merged into performance analytics, pooled across

instruments, or presented as a reconciled account ledger. This is historical

lifecycle visibility only; it adds no account or trade mutation controls. The

focused workstation suite and account rendering smoke test passed in the

disposable validation copy. The application was not started and no broker or

exchange route was exercised.



## Operations runtime and feed status — 2026-12-09



Operations now renders the existing `RealTimeEngine.statuses()` snapshot per

instrument, including canonical instrument ID, subscription status and event

counters, last event and closed-candle timestamps, processed bars, rejected

candles, and whether an open position is present. These are per-instrument

runtime/feed snapshots. They do not establish separate background worker

process health, feed authenticity, candle completeness, or a reconciled PAPER

account. The dashboard smoke test verifies the table mapping; no runtime or

provider was started for this change.



## Persisted PAPER lifecycle order history — 2026-12-09



The PAPER Account workspace now shows a bounded list of rows read from the

lifecycle store's order and decision records alongside the existing volatile

runtime intent view. The read uses diagnostic state so unresolved rows remain

visible even when normal recovery is blocked; reason text is bounded and

secret-like values are redacted. This diagnostic list does not run the full

recovery validation, establish ledger consistency, prove a fill, or represent

an exchange order. The two views are not merged. Focused store and dashboard

tests passed in the disposable validation copy; no PAPER runtime or external

exchange was started.





## Runtime candle-gap visibility — 2026-12-09



The Data Centre transport diagnostics now expose the continuity tracker's

currently recorded unrepaired gaps for the selected verified REST transport,

including the prior and next candle starts and the missing-candle count. This

is bounded to the monitored symbols and gap records. A status of

`NO_GAP_RECORDED_IN_OBSERVED_CANDLES` means only that this in-memory tracker

currently has no recorded gap for its observed candle sequence; it is not a

provider-authenticity, session-correctness, complete-history, or continuity

certificate. `NOT_EXPOSED` and `STATUS_UNAVAILABLE` remain explicit when that

evidence cannot be read. Local cache interval counts remain separately labelled

estimates. No runtime transport, exchange, or PAPER execution was started.





## Diagnostic backtest export provenance — 2026-12-09



The saved diagnostic result response and its JSON export now include the run

configuration bound to the persisted job: strategy and policy versions,

selected R:R, dataset name and SHA-256, symbol, timeframe, and the UTC

start-inclusive/end-exclusive window. The result marks reproducibility as

partial and lists provider authenticity, source revision identity, and full

runtime/dependency pinning as not established. Existing saved result files

remain in their original schema; this metadata is joined from the separately

persisted job record at read time. This does not certify the source data or

make a diagnostic run confirmatory/OOS evidence.





## Diagnostic software-environment fingerprint — 2026-12-09



New diagnostic backtest jobs now capture Python implementation/version, OS

system/release, and SHA-256 fingerprints for `requirements.txt` and

`BUILD_MANIFEST.sha256`. The exported run configuration includes those scalar

values. This identifies declared inputs at submission time only; it does not

record the installed package versions, fully pin the runtime, prove the source

tree was pristine, or establish provider authenticity. The result therefore

remains diagnostic-only and does not claim exact reproducibility or OOS

independence. Older saved jobs without this field remain readable and report

no environment fingerprint.





## Diagnostic run comparison — 2026-12-09



When two completed diagnostic runs are compared, Research Lab now shows a

separate per-run configuration/provenance table before the common numeric

metric deltas. It compares strategy and policy identity, selected R:R, dataset

name/status/hash, symbol/timeframe, UTC window, and captured software

fingerprint fields. The status is `SAME`, `DIFFERS`, or `UNKNOWN`; missing

metadata in older runs is not treated as a match. Runs remain separate

observations: no metrics, trades, or equity paths are pooled. This comparison

does not certify reproducibility, data authenticity, OOS independence, or an

edge.



## PAPER account starting-balance visibility — 2026-12-09



The authenticated runtime snapshot now includes the persisted starting balance

for each instrument runtime. The Command Center and PAPER Account display that

value per runtime and state explicitly that these balances are not centrally

allocated or unique shared capital. The change is read-only: it does not add

account creation, balance mutation, reservation, or reconciliation controls.

The existing lifecycle databases remain the per-instrument authorities; a

portfolio-wide capital ledger is not established by this view.



## PAPER margin and P&L visibility — 2026-12-10



The read-only runtime snapshot and PAPER account views also expose each

instrument runtime's reported free margin, used margin, realized P&L, and

unrealized P&L from its existing `AccountState`. These are per-runtime values,

not a shared account or an authoritative reservation ledger. In particular,

reported used margin must not be interpreted as a durable reservation total.

The dashboard adds no balance, margin, or position mutation controls, and this

display does not establish cross-runtime reconciliation or portfolio-wide

capital availability.



## PAPER performance view isolation — 2026-12-10



The Analytics workspace now renders canonical closed-trade metrics and the

equity/drawdown detail selector per instrument runtime. The backend also

supplies a cross-runtime aggregate, but the workstation does not present that

aggregate as a shared portfolio result. P&L currency metadata is not exposed,

and no cross-runtime account or equity reconciliation is established. If

per-instrument reports are missing, the view reports them unavailable instead

of substituting the aggregate.



## Local receipt-age display — 2026-12-10



Market Data now displays the elapsed time since the latest locally received

event and closed-candle delivery. The age is derived from the subscription's

local receipt timestamp and the browser clock; it is not the provider's candle

timestamp or a new freshness/admission decision. The existing backend

subscription status and PAPER candle freshness gate remain authoritative.



## Global public socket evidence recheck — 2026-12-10



The read-only verifier was run against the retained Global `BTCUSDT` timed-

rollover candidate:



```powershell

python scripts/verify_delta_global_evidence.py --bundle data/fixtures/delta/observed_global_btcusdt_candle_rollover_timed_20260918.json --symbols BTCUSDT

```



It exited 1 with `GLOBAL_EVIDENCE_BLOCKED`. Endpoint, symbol, capture shape,

frame integrity, three candle updates, and a subscription echo passed.

`trades_present` failed (zero trade frames) and `candle_rollover` failed

(only one distinct candle start). A read-only sweep of all nine retained

`observed_global_btcusdt_*.json` candidates through `verify_single_session`

found zero passing single-session bundles. The client-reconnect bundle also

does not satisfy the single-session candle gate.



`python -B -m unittest tests.test_verified_socket_transport_phase2 -v`

passed 5 tests in the disposable validation checkout. These tests use a fake

socket and synthetic frames; they verify fail-closed behavior and transport

gates, not provider connectivity or real capture evidence.



The verified transport remains disconnected from the local PAPER launcher.

`core/runtime/verified_runtime.py` uses a zero-quantity `PaperFillSink` and is

not a substitute for the existing PAPER account/lifecycle path. Do not enable

a socket or route its events into strategy execution until the real capture

contract passes and an explicit integration to the existing PAPER lifecycle

is validated. The current phase therefore remains **VERIFIED REAL

MARKET-DATA SETUP — NOT ESTABLISHED**. Fresh provider evidence and subsequent

runtime integration work are still required; no external connection was made

during this audit.



## Opt-in public REST PAPER transport — offline revalidation — 2026-12-10



The separate Delta public-history REST transport is connected to the existing

PAPER `RealTimeEngine` subscription seam. It is disabled by default and is

selected only through the authenticated local startup profile, which the

launcher applies for the next process start. The launcher selects the local

PAPER lifecycle directory for the raw and normalized journals and requires an

operator-selected finite maximum candle age. The running process does not

change when the profile is saved.



Offline validation ran in the disposable checkout

`C:\Users\Admin\Projects\quantengine-local-diagnostic-validation-20261209`;

the relevant source and test files matched the current repository by SHA-256.

The commands were:



```powershell

python -B -m unittest tests.test_verified_rest_candle_transport_phase2 -v

python -B -m unittest tests.test_local_market_data_profile_phase1 -v

```



The REST transport group passed 13 tests (0 failed; test runtime 2.721 s).

The local profile group passed 6 tests (0 failed; test runtime 0.027 s).

Coverage includes explicit opt-in and age validation, fake public-history

responses, temporary journal round trips and recovery, later-bucket candle

finality, missed-interval refusal, dispatcher refusal, and uncertain callback

blocking. No provider request or PAPER application startup was performed in

this revalidation. These tests do not establish live Delta connectivity,

provider authenticity, history completeness, exchange-session correctness,

or strategy eligibility. The integration is available for an explicitly

configured local PAPER run that the operator performs; do not infer that the

selected source is validated merely from the saved profile or offline tests.



The public Global WebSocket route remains separately blocked until fresh

capture evidence satisfies its evidence gate. The REST option does not weaken

or satisfy that WebSocket requirement.



## Delta product normalization and PAPER contract gate — 2026-12-10



An offline regression test now covers the boundary between

`data/delta/product_normalizer.py::DeltaProductNormalizer.normalize` and

`core/risk/contract_spec_factory.py::contract_spec_from_instrument`.

`tests.test_verified_contract_phase5.TestVerifiedContractSpec.test_delta_normalizer_quantity_value_does_not_certify_contract`

constructs a Delta-shaped product row with `contract_value=0.001`. The

normalizer exposes that value through the legacy `Instrument.quantity_step`

field, but the verified contract factory returns no executable specification

and requires external venue verification evidence. The focused test and the

entire `tests.test_verified_contract_phase5` module passed in the disposable

validation checkout (1 targeted test; 10 module tests).



This test documents the current fail-closed boundary; it does not establish

the provider meaning of every product's contract value or authorize PAPER

entry. Keep contract sizing unavailable until the required verified contract

kind, multiplier, venue source, and verification timestamp are supplied by an

approved evidence path. No provider request or runtime entry was attempted.



## Public Delta history endpoint probe — 2026-12-10



After the one-attempt diagnostic change, one direct unauthenticated read used

the same `DeltaHistory.candle_rows` method as the workstation candle check and

the opt-in REST transport. It queried Global `BTCUSDT`, `1m`, over the preceding

24 hours through `api.delta.exchange`, with `DeltaREST(max_retries=0)`. The

response contained 1,437 rows; all 1,437 passed the probe's minute-alignment,

finite positive OHLC, and basic OHLC geometry checks. The latest returned

bucket was `2026-12-10T12:38:00Z`, observed about 39 seconds after that bucket

started. No candle rows were saved; no credentials were loaded; the response

was not sent to the runtime or strategy pipeline.



This confirms public endpoint reachability and a usable-shaped historical

response for that request only. It does not establish a complete 24-hour

interval (the response had fewer than 1,440 rows), absence of gaps or duplicate

timestamps, candle finality, ongoing feed health, exchange/provider identity

beyond the configured host, instrument contract semantics, or PAPER entry

eligibility. The latest row may still be forming. The separately configured

runtime transport and its strategy admission remain unverified against this

live response; PAPER / RESEARCH ONLY — LIVE NO-GO remains in force.



## Workstation candle diagnostic live response — 2026-12-10



The actual `_delta_public_candle_check("BTCUSDT")` helper was invoked once

directly, without starting the workstation or loading credentials. It returned

`public_api_state=REACHABLE`, `candle_state=ROWS_AVAILABLE`, 1,440 rows, 1,440

basic valid OHLC rows, zero invalid rows, `duplicate_timestamps=false`, and

`timestamps_ordered=false`. The newest reported candle start was

`1796906460` (`2026-12-10T12:41:00Z`); the endpoint response was not retained.

The dashboard now renders provider-order status, duplicate-timestamp status,

and the latest returned timestamp alongside row and OHLC counts.



The unordered response is expected to be handled by the opt-in REST transport,

whose `_ordered_rows` path sorts by timestamp before ingestion. An offline

regression test now verifies that ordering behavior. This probe does not verify

the absence of missing intervals, candle finality, long-running feed freshness,

or runtime-to-strategy delivery. A one-time diagnostic response is not evidence

that the local engine is receiving or processing candles.



The diagnostic now computes `internal_gap_intervals` between distinct,

minute-aligned timestamps in the returned rows, and the Market Data result

displays that count. This measures only gaps inside the returned timestamp

range; it cannot detect missing leading/trailing coverage or certify that the

provider returned the complete requested period. The live response recorded

above predates this field, so no internal-gap count is inferred for it.



## Research dataset onboarding — 2026-12-10



The authenticated Research Lab now lets the local PAPER administrator import

a workstation-selected `gate-a-raw-v1` JSON file into the repository's fixed

`data/history` cache. The import API accepts no filesystem path, requires an

explicit confirmation, checks strict JSON/schema/instrument/timeframe and

timestamp ordering, stores the original UTF-8 bytes under a SHA-256-derived

filename without replacing an existing file, and leaves the record classified

`UNVERIFIED_LOCAL_CACHE`. Read-only resolver roles cannot import. The dashboard

refreshes its dataset catalog after the import response.



Twenty-one focused service/API tests passed in the disposable validation

checkout, including a real loopback API-to-content-addressed-storage test; the

Research Lab dashboard smoke test also passed. The full browser experience and

a user-supplied dataset were not exercised. This is a local data onboarding

aid only; it does not verify provider identity, candle completeness, or OOS

independence, and it does not enable strategy activation, PAPER entries, or

live execution.



## Offline REST transport to PAPER intake integration — 2026-12-10



An additional integration test drives a closed candle through the actual

`VerifiedRestCandleTransport` ingestion and dispatch code, routes it through

`RealTimeEngine._on_closed_candle` using the canonical `(exchange,

instrument_id)` key, and invokes the actual `PaperRuntime.process_closed_candle`

freshness gate. The test confirms that an accepted candle reaches the runtime

engine interface and appears in the bounded processed-candle view. It then

advances one bar and confirms a candle that passes feed continuity but is too

old for the runtime freshness threshold is rejected before `run_candle`.



Validation ran in the disposable checkout

`C:\Users\Admin\Projects\quantengine-rest-paper-integration-validation-20261210-212000`

with Python 3.12.10: `python -B -m unittest

tests.test_verified_rest_candle_transport_phase2 -v` passed 15 tests. All

provider rows and the runtime engine callback were test doubles; no Delta

request, application process, strategy evaluation, PAPER order/fill, or laptop

browser session was used. This verifies the offline delivery and admission

boundary only. Provider authenticity, a continuously running poll loop,

real-time feed freshness, and strategy-decision behavior remain unverified.



## First-run authentication and launcher verification — 2026-12-10



The focused `tests.test_local_first_run_setup_phase1` group was rerun in the

disposable validation checkout with Python 3.12.10:

`python -B -m unittest tests.test_local_first_run_setup_phase1 -v` passed 11

tests in 9.543 seconds. It covers browser bootstrap/login, local auth-store

creation without configured SID values, CLI import from outside the repository,

health routing, process locking, and graceful-stop hooks. The suite uses

temporary auth/state and test servers; it is not a full local PAPER engine

launch or laptop browser verification.



## Saved diagnostic setup extension — 2026-12-10



Research Lab supports named, local diagnostic presets that pin the selected

dataset bytes/window, executable strategy version, policy version, and exact

selected target. Preset persistence is separate from job/result history;

running a preset is refused when the captured strategy or policy identity

drifts. Save, run, and delete are separately confirmed authenticated admin

actions. Validation ran only in the disposable checkout

`C:\Users\Admin\Projects\quantengine-saved-research-setups-validation-20261210-223000`:

31 service/API tests passed and `node tests/dashboard_research_compare_smoke.js`

passed. The existing user checkout and PAPER engine were not used for testing.

Presets are diagnostic conveniences; this increment does not create an

experiment registry, freeze-before-evaluation evidence, independent OOS

certification, or performance claims.



## Operations lifecycle status display — 2026-12-10



The Operations workspace now renders the actual EngineLifecycle `engine_started`,

`lifecycle_state`, `control_thread_alive`, and `last_error` fields as separate

read-only status cards. The UI labels this the lifecycle control/poll thread;

it does not claim to enumerate all market-data, strategy, or scheduler workers.

The existing per-instrument feed/runtime table remains the separate source for

those snapshots.



In the disposable validation checkout, `node

tests/dashboard_operations_smoke.js` and `node

tests/dashboard_account_permissions_smoke.js` both passed. The focused API and

read-only surface command `python -B -m unittest

tests.test_paper_workstation_readonly tests.test_workstation_application_api_phase1 -v`

passed 39 tests in 32.793 seconds with Python 3.12.10. These checks exercised

the renderer and authenticated read-only API contracts; they did not start a

full PAPER engine or validate all background workers on the laptop.



## Explicit local PAPER starting capital — 2026-12-10



The PAPER Account workspace now provides an authenticated, configuration-only

starting-capital profile for newly created per-instrument runtime accounts.

The local administrator enters an amount independently for each active

`EXCHANGE:instrument_id`; there is no default or shared portfolio balance.

The profile is validated, atomically replaced, and audited with previous and

requested values. It applies only on a later local launcher start when no

lifecycle account already exists for the instrument. A persisted lifecycle

account remains authoritative and cannot be reseeded through this route.



When launched by `scripts/run_local_paper.py`, an absent explicit seed is

reported and blocks strategy candle processing for a new account as well as

new PAPER entry arming; feed diagnostics remain available and no implicit

starting balance is persisted as lifecycle authority. Restored account state

continues to be usable for normal open-position management. The profile never arms a

strategy or changes strategy/R:R/risk behavior. It does not establish a shared

capital ledger, crash durability, profitability, or live readiness.



The local backup archive includes this validated, non-secret next-launch

starting-capital profile. On a destination laptop, restored lifecycle account

state remains authoritative and is never reseeded; the profile applies only to

new accounts without restored lifecycle state. Review the imported per-

instrument amounts before startup. Operator authentication, machine-bound

exchange credentials, repository strategy policy, and frozen research artifacts

remain excluded from local-state archives.



## Local workstation continuation validation — 2026-12-10



Additional validation ran from the disposable checkout

`C:\Users\Admin\Projects\quantengine-paper-capital-validation-20261210-r5`

with Python 3.12.10. A combined command covering credential-vault, verified

REST transport, exchange-workstation API, research API, and diagnostic

backtest service tests ran 65 tests: 64 passed and one REST-to-PAPER routing

fixture failed because it constructed `PaperRuntime` with `__new__` and omitted

the account checkpoint lock initialized by normal construction. The existing

test fixture was corrected to initialize that lock. Afterward, the full

`tests.test_verified_rest_candle_transport_phase2` group passed 15 tests, and

the isolated REST-to-PAPER handoff test passed.



The separate focused auth/workstation integration command

`python -B -m unittest tests.test_local_first_run_setup_phase1

tests.test_strategy_configuration_workstation_api

tests.test_workstation_application_api_phase1

tests.test_local_paper_account_profile

tests.test_local_market_data_profile_phase1 -v` passed 42 tests in 48.456

seconds. It covered browser bootstrap/login API, server-side roles, configured

strategy registration and target-save gates, and per-instrument account and

market-data profiles. It did not save a target or modify the laptop's account.



`python -B -m pytest tests/test_strategy_rr_policy_m10.py

tests/test_paper_runtime_h3_lifecycle.py -q` passed 56 tests and 6 subtests in

19.18 seconds. The pytest snapshot guard covered 2,866 files, started pristine,

restored none, and found no test-added files. This exercises active-policy

target/risk calculations and explicit-order PAPER lifecycle capture/recovery;

it does not prove a live strategy signal generated a PAPER order.



The six dashboard smoke checks passed: operations, security audit, candle

chart, research comparison, account permissions, and PAPER account/performance.

`python -B scripts/paper_operator_admin.py --help` also exited successfully in

the disposable checkout; it performed no account operation. Strict manifest

verification passed after the authorized test and documentation changes.



The PowerShell launcher wrapper itself was not end-to-end verified in this

continuation. The prior isolated `scripts/run_local_paper.py` startup,

first-admin browser API, login/logout, and graceful-stop checks remain separate

evidence. This continuation did not test a strategy-generated PAPER fill,

exchange credential permissions, or laptop browser rendering. The project

remains **PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED**.



## Starting-capital profile in local-state backups — 2026-12-10



New local-state archives now include the validated non-secret

`local-platform/paper-account-profile.json` alongside lifecycle data,

diagnostic backtest history, and the market-data profile. Restore verifies the

profile before installation and refuses a conflicting existing profile before

installing any other archive group. Restored lifecycle account state remains

authoritative and is never reseeded from the profile. Older v1 archives without

this optional profile remain restorable. Operator authentication and the

machine-bound credential vault remain excluded.



The change was reproduced in the disposable checkout before implementation:

the new tests observed a 5-file archive instead of 6 and accepted a conflicting

capital profile. After the change,

`python -B -m unittest tests.test_local_platform_backup -v` passed 9 tests in

4.356 seconds. The tests used temporary source and destination data roots; no

real LocalAppData state or running engine was backed up or restored. This does

not establish cross-store atomicity or OS-crash/power-loss durability.



## Command Center local setup checklist — 2026-12-11



The authenticated Overview now reads the existing local market-data profile,

per-instrument starting-capital status, and the existing built-in strategy

configuration/entry preflight. It labels saved next-launch settings separately

from current feed event evidence, identifies active runtimes missing explicit

capital, and shows the strategy's explicit-target and process-local entry-gate

status. Each row links to its existing workspace. The checklist is read-only:

it saves no setting, arms no strategy, and does not claim that event receipt

proves admitted or valid strategy candles.



`node tests/dashboard_local_readiness_smoke.js` passed. The smoke covers an

unconfigured market profile, no feed events, missing per-instrument capital,

missing explicit strategy target, workspace navigation, and permission-limited

status. The existing dashboard operations, PAPER account/performance, research

comparison, candle chart, and security audit smoke commands also passed in the

same validation batch. This UI summary does not implement economic PAPER

account/order controls, a portfolio ledger, provider verification, strategy

signal generation, or confirmatory OOS workflows.

## Diagnostic result export — 2026-12-11

The authenticated Research Lab's completed detailed-result view supports a
browser download of the full diagnostic report as JSON and closed trade rows as
CSV. The dashboard fetches the report through the existing local workstation
API; that route requires `research.read` and the service serves detail only
when the completed result artifact passes its stored SHA-256 and schema checks.
The JSON preserves run configuration and reproducibility limitations. CSV
cells are quoted and formula-like string values are neutralized. Browser object
URLs are released after initiating the download. Files are generated in the
browser and saved through the user's normal download flow; the server does not
create a second exported copy.

`node tests/dashboard_research_compare_smoke.js` passed with mocked result data.
The smoke exercised the result-view API call, CSV and JSON download handlers,
CSV formula-like text handling, and object URL cleanup. It did not run a
backtest, contact a provider, or verify laptop browser download behavior. The
exported content remains `DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE`; this does not
establish source authenticity, OOS independence, reproducibility, or a trading
edge.


## Per-instrument PAPER realized-capital ledger — 2026-12-11

The PAPER lifecycle store schema now includes an append-only
`paper_account_ledger` table. For a newly initialized runtime account, the
ledger records the runtime account's configured `starting_balance`; each
completed close then adds one `REALIZED_TRADE_PNL` row linked to the persisted
Trade and the completing candle. The row uses `Trade.pnl`, which is the
existing net P&L after recorded commission and slippage. An unrealized position
does not create a capital entry or change the ledger balance. Account
snapshot, close transition, completed-candle marker, and ledger entries commit
in one lifecycle SQLite transaction, and read paths verify ledger arithmetic
against the closed Trade and current persisted account balance.

Existing schema-v3 stores receive a hash-named, integrity-checked SQLite
backup before the additive schema-v4 migration. Earlier account activity is
not reconstructed. On the next completed candle after migration, the prior
persisted balance is recorded as a `BASELINE`, explicitly labeled as partial
history. The workstation reports the coverage status and balance comparison.
The separate local capital-readiness view identifies whether an
operator-selected seed is explicit; a ledger seed is virtual account state,
not evidence of operator funding. It does not treat baseline history as a
complete transaction history.

This is a per-instrument PAPER ledger. It does not implement deposits,
withdrawals, reservations, shared capital, or cross-instrument allocation.
It is not broker reconciliation, cryptographic tamper resistance, or proof of
OS-crash/power-loss durability. Migration and startup of a currently running
installation require the operator to stop QuantEngine first and follow the
documented offline backup workflow; this implementation did not migrate the
user's open runtime database.
The read-only dashboard shows entry sequence, total entry count, current balance
and reconciliation state. It displays the most recent 200 rows and explicitly
marks when older ledger entries are not included in the current view.

The PAPER Account workspace also identifies the active fill behavior as
`FULL FILL OR REJECT`. The supported `PaperTradingEngine` path hands a
validated order to `TradeSimulator.open_trade`, which either creates a complete
Trade or returns refusal; the current PAPER lifecycle record and ledger do not
represent partial fills. The separate queue-aware research engine is not wired
to this runtime. The UI does not infer order-book depth or claim partial-fill
simulation.

The Performance Analytics workspace provides a persisted PAPER result summary grouped by the runtime instrument label and strategy ID. The backend derives counts, wins/losses, net P&L, expectancy, win rate, profit factor, and commission/slippage coverage from every closed row in lifecycle stores attached to currently running runtimes. Recent trade-detail rows remain bounded to 200; the grouped summary is not limited by that display cap. Missing or invalid strategy identity/P&L rows are counted as excluded, and the commission-plus-slippage total is withheld unless every included row has valid nonnegative commission and slippage. A store read error marks coverage partial. Detached/retired stores are outside this view. It does not build per-strategy drawdown/equity curves, combine instruments, establish OOS independence, or claim profitability.

## Read-only older PAPER ledger pages — 2026-12-11

PAPER Account now offers an explicit “Load earlier entries” action for each
instrument whose validated ledger contains rows older than the initial 200-row
snapshot. Pages use the canonical exchange/instrument identity and the oldest
currently displayed sequence as a cursor. Each request requires the existing
`paper_account.read` permission, resolves exactly one active runtime, and
re-runs the lifecycle ledger integrity and arithmetic checks before returning
at most 200 earlier rows. Duplicate runtime matches fail closed; no account or
ledger state is mutated. The dashboard merges rows by sequence and keeps
instrument ledgers separate.

Focused verification passed: the ledger-store cursor test passed (1 test), the
authenticated application-API permission and identity test passed (1 test),
and `node tests/dashboard_paper_account_smoke.js` passed with a mocked older
page and confirmed that the UI requests the expected encoded instrument and
cursor. The store test ran with pytest's repository `conftest.py` explicitly
disabled because that guard restores manifest-covered files and the checkout
contains preserved user modifications; its temporary database stayed in the
test temporary directory. This does not establish full-suite behavior or
crash/power-loss durability.

### Per-instrument realized-balance chart — 2026-12-11

PAPER Account now renders a separate SVG balance history for each instrument
from the validated `account_ledgers[].entries[].balance_after` rows already
returned by the lifecycle store. The x-axis uses the ledger sequence, not an
inferred wall-clock or mark-to-market series. The chart is withheld for
uncertified coverage, empty history, malformed or unordered values, and
sequence gaps. A `PARTIAL_FROM_MIGRATION_BASELINE` series is displayed with an
explicit partial-history label. Bounded snapshots that omit older rows say so;
loading earlier ledger pages redraws the curve using the merged sequence.
Instrument ledgers are never pooled. The panel explicitly says that the graph
is a realized ledger balance, excludes unrealized P&L, and is not a
marked-to-market equity curve. This remains a read-only display: it adds no
account mutation, order submission, or capital reservation route.

`node tests/dashboard_paper_account_smoke.js` passed twice with Node v24.19.0
after the dashboard/test update. It covers the separate per-instrument chart,
truncated-window labeling, page-driven redraw, partial migration labeling,
uncertified coverage refusal, and sequence-gap refusal. Earlier attempts in
the same editing cycle failed on the new test assertions and one stale
operations-label assertion; the harness assertions were corrected to match
the existing DOM helper and current operations wording, then the final two
runs passed. The smoke uses a mocked dashboard snapshot and page response; it
does not exercise a user's actual database or prove live account reconciliation.

## Allowlisted historical research summaries — 2026-12-11

The Research Lab now offers on-demand, summary-only views for the explicitly
allowlisted Phase 17, 18, 19, 30, and 33 JSON reports. The API requires the
existing `research.read` permission and accepts the SHA-256 fingerprint shown
in the archive inventory. It rechecks the current bytes, rejects unsupported,
stale, oversized, malformed, or reparse-point files, and returns only fixed
scalar fields for each report profile. Raw report contents and arbitrary JSON
fields are not exposed. The Phase 33 profile is additionally pinned to its
recorded expected SHA-256; this read-only view does not run its builder or
evaluation.

Every response is classified `DIAGNOSTIC_ONLY_UNVERIFIED_ARCHIVE`. Source
authenticity, OOS independence, and trading edge remain
`NOT_ESTABLISHED`; the view does not re-evaluate historical reports using the
current active strategy policy. This is a bounded presentation of existing
local artifacts, not an experiment registry or a validation result. The
allowlist and schemas are intentionally explicit; other archive files remain
metadata-only.

## Known worker status in Operations — 2026-12-11

Operations now includes a detached, read-only inventory of the worker seams
that the current runtime actually exposes: the EngineLifecycle poll thread,
an asynchronous universe-refresh worker when present, per-symbol subscription
state, and recognized transport threads. Error content is withheld; only an
error-presence status is shown. The coverage label is
`KNOWN_COMPONENTS_ONLY`. This inventory does not discover arbitrary process
threads and does not prove candle freshness, successful strategy processing,
or entry readiness. Components without an exposed worker seam remain unknown.


## PAPER strategy evaluation control — 2026-12-11

The currently wired PAPER strategy now has two separate authenticated,
process-local controls. START_EVALUATION enables the setup/decision/order/
risk stages after an explicit strategy definition and selected policy validate;
it does not arm entries. ARM_ENTRIES remains a separate action and now
requires evaluation to be running in addition to its existing capital,
contract, scope, lifecycle, and risk-policy checks. Stopping evaluation
immediately disarms entries.

While evaluation is stopped and the runtime is flat, candles continue through
market, indicator, and structure stages, while setup creation, decisions,
execution-intent creation, and risk sizing are skipped. If a PAPER position is
already open, strategy-stage evaluation remains enabled for that runtime so
existing management signals continue; simulator stop/target handling and
lifecycle persistence are unaffected. The gate is in memory and defaults to
stopped after process restart. Strategy registration alone does not start it.

Validation in the disposable checkout
C:\Users\Admin\Projects\quantengine-evaluation-validation-20261211 ran
python -B -m unittest tests.test_paper_strategy_evaluation_gate
tests.test_strategy_configuration_workstation_api
tests.test_paper_runtime_h3_lifecycle -v: 22 tests passed after correcting
two test-only assertion/setup errors found during the first runs. Coverage
includes stopped-stage skipping with live indicator updates, explicit start
without entry arming, start refusal without a selected target, stop disarming,
admin authorization/audit, flat-runtime gate forwarding, and open-position
management continuity. This does not exercise a live feed, a user browser, an
actual strategy-generated fill, or real market-data readiness. Dynamic
selection among multiple strategy implementations remains unavailable.

### Follow-up validation — 2026-12-11

The evaluation-control changes were synchronized by SHA-256 into the same
disposable checkout before rerunning focused coverage. The exact command
`python -B -m unittest tests.test_paper_strategy_evaluation_gate
tests.test_strategy_configuration_workstation_api
tests.test_paper_runtime_h3_lifecycle -v` completed with exit code 0:
22 tests passed in 25.539 seconds. Python was 3.12.10 and Node was 24.19.0.

`node tests/dashboard_paper_evaluation_smoke.js`,
`node tests/dashboard_local_readiness_smoke.js`, and
`node tests/dashboard_operations_smoke.js` each passed. An initial combined
dashboard command mistakenly named the nonexistent
`dashboard_local_operations_smoke.js`; that command exited 1 after the first
two smokes had passed. It was corrected to the existing
`dashboard_operations_smoke.js`, which passed separately.

An adjacent unittest run of
`tests.test_realtime_chain_11c` and `tests.test_paper_main_runtime` ran 20
tests: 12 passed, 7 errored, and 1 failed. The six PAPER engine errors and
one clean-restart error stop at `RealtimeEngine._reconcile` because those
fixtures provide no fenced lifecycle store. The remaining failure is the
process determinism assertion expecting `orders 4` but receiving `orders 0`.
These failures do not reach the new evaluation-gate assertions and are not
classified as introduced by this change; they leave those adjacent runtime
paths unverified. The other requested `test_phase206/207/208` modules contain
pytest-style tests and produced `Ran 0 tests` under unittest (exit code 1),
so they were not counted as executed coverage. No pytest command was used.

This evidence is limited to a disposable checkout. It does not establish
live-feed readiness, multi-strategy runtime selection, strategy-generated
fills, or behavior in the user's already-running local application.

### Market-data gate fixture follow-up — 2026-12-11

The Phase 206–208 tests were then copied to `isolated_pytest_cases` in the
disposable checkout and executed with
`PYTHONPATH=<disposable checkout> python -B -m pytest -p no:cacheprovider
<isolated_pytest_cases>`; the repository `tests/conftest.py` was not an
ancestor and did not run. The first isolated execution produced 15 passes and
2 fixture failures. The failures were caused by stale `__new__` setup: the
Phase 207 fixture assigned read-only public views and omitted a fenced
lifecycle directory; the Phase 208 fixture omitted the new evaluation-gate
field. The fixtures now initialize the engine's internal test state and
assert that the evaluation gate is passed into each new PAPER runtime. The
same isolated command then passed all 17 tests in 0.63 seconds. No production
code was changed for this follow-up. These tests validate the entry-gate
constructor and handoff contracts; they do not establish a verified provider
feed or runtime market-data freshness.

### Diagnostic research workflow evidence — 2026-12-11

The disposable checkout ran
`python -B -m unittest tests.test_local_diagnostic_backtest_service -v`:
23 tests passed in 2.425 seconds. The tests cover local dataset validation,
hash-bound job persistence, saved setup validation, restart-visible completed
results, bounded trade/equity result artifacts, and diagnostic-only labeling.
`node tests/dashboard_research_compare_smoke.js` passed its comparison and
CSV/JSON export checks. This establishes the existing local diagnostic
backtest history workflow only; it does not implement or certify a
confirmatory experiment registry, walk-forward independence, or OOS evidence.

### Read-only public market-data probe — 2026-12-11

The current local profile was loaded without modification and reports
`transport=DISABLED`, `symbols=null`, and no freshness threshold. No market-data
profile was saved or applied to the user's running process.

From the disposable checkout, the existing `DeltaREST` adapter made an
unauthenticated public `GET /v2/products` and found BTCUSDT reported as live
and operational. `DeltaHistory.candle_rows` then made a public
`GET /v2/history/candles` for BTCUSDT at 1-minute resolution over the prior
hour. It returned 47 OHLCV rows; all 47 had finite, valid OHLCV geometry,
minute-aligned unique timestamps, and a continuous 60-second spacing. The
observed timestamp range was 1796987820 through 1796990580. No prices or
credentials were logged, and no data was persisted by this probe. Delta's
official REST documentation describes the historical candle endpoint as
public and unauthenticated: <https://docs.delta.exchange/>.

This proves one successful public adapter read at that time. It does not prove
the user's saved startup profile, an active runtime subscription, candle
delivery into the strategy pipeline, ongoing freshness/reconnect behavior, or
market-data authenticity beyond the responding provider endpoint. The default
profile remains disabled; enabling it requires the operator to select the
exchange, symbols, and freshness limit in the dashboard and restart the local
PAPER process. Strategy evaluation and entry authorization remain separate
controls.

### Catalog-bound dashboard candle diagnostic — 2026-12-15

The Market Data workspace's one-shot public candle diagnostic now loads the
saved next-launch profile and current public product catalog, offers only
live, operational Delta Global perpetual symbols, and initially selects a
symbol from the saved profile when one is still listed. It no longer sends a
hard-coded `BTCUSDT` independent of the operator's configured symbol. If the
profile/catalog cannot be loaded or contains no selectable product, the
diagnostic does not send a candle request. The result explicitly says that
this single unauthenticated history request does not check the active runtime
transport. It does not change the saved profile or running process.
If a saved profile has symbols but none remain in the live product catalog,
the diagnostic stays disabled rather than silently checking a different
market. A profile with no symbol override may still choose a catalog-listed
symbol for this independent one-shot check.

The dashboard smoke test and focused local profile/API tests passed for this
UI handoff. They use synthetic responses and establish no current Delta
availability, product suitability, continuous candle delivery, contract
verification, or PAPER entry readiness.

The same handoff now fails closed if an enabled REST profile has no explicit
symbol list. The profile API/store refuses to publish such a profile, and the
launcher refuses a legacy enabled profile without symbols rather than falling
back to repository `SYMBOLS`. The Command Center and Market Data editor call
out this legacy state and require the operator to select and save catalog
products. Disabled profiles may still have no symbol override. Focused tests
cover API refusal without publishing state, refusal of a legacy enabled
profile before launcher environment mutation, and exact symbol propagation.
A fresh-process integration regression seeds a stale shell `SYMBOLS` value,
applies a temporary local profile, then imports `config.settings.Settings` and
confirms the runtime sees the profile's exact symbol order.

### Isolated full-app startup and stop — 2026-12-11

The current source was launched from the disposable checkout using
`python -B <absolute-path>\scripts\run_local_paper.py`, with a separate
`LOCALAPPDATA` under that checkout and PAPER services on loopback ports 18888
and 18889. The dashboard returned HTTP 200; the application API setup-status
route returned HTTP 200 and `initial_admin_required=True`. No administrator
was created. The profile was absent in the isolated data directory, so the
launcher kept the market-data transport disabled. The process was stopped
using the repository's `stop_quantengine.ps1`; it reported a clean stop and
the process exited with code 0. No orders, broker routes, real credentials,
or user-local profile/database were used.

The first harness attempt used a relative launcher argument and the stop
script refused to signal that process because it requires the absolute
launcher path. That isolated process was then stopped through its nonce-bound
local stop request after confirming the exact PID and repository root. The
corrected absolute-path run passed both health checks and the official stop
script. This verifies the local runner, loopback services, first-run status,
and graceful shutdown in isolation; it does not verify the PowerShell
wrapper's fixed default ports against the user's already-running instance or
the user's saved configuration.

### Delta saved-key diagnostic endpoint correction — 2026-12-11

The saved-key diagnostic previously sent a signed `GET /v2/profile`. Delta's
official API reference states that this endpoint is no longer accessible
using API keys from 19 August 2026. The diagnostic now sends one signed
`GET /v2/users/trading_preferences` request, which Delta documents as an
authenticated GET; the response is discarded in the application. No wallet,
position, order, or trading endpoint is requested. The API continues to report
provider permissions as `NOT_VERIFIED`; a successful request only shows that
this endpoint accepted the signed request. The dashboard asks for explicit
confirmation before making the request. This change was verified with a fake
transport only; no saved credential or provider endpoint was used.

Sources: [Delta Global REST API documentation](https://docs-global.delta.exchange/)
documents the authenticated `GET /users/trading_preferences` endpoint;
[Delta REST API documentation](https://docs.delta.exchange/) records the
`/v2/profile` API-key deprecation effective 19 August 2026. The documentation
does not provide a specific permission matrix for the preferences endpoint,
so the workstation does not claim that a particular key scope was verified.

Focused validation was run in the disposable copy
`C:\Users\Admin\Projects\quantengine-credential-check-20261211` using
Python 3.12.10:

- `python -m unittest discover -s tests -p test_exchange_workstation_phase2.py -k credential_auth_check -v` — 3 passed, 0 failed, exit 0.
- `python -m unittest discover -s tests -p test_exchange_workstation_phase2.py -k saved_credential_check -v` — 2 passed, 0 failed, exit 0.
- Broader `python -m unittest discover -s tests -p test_exchange_workstation_phase2.py -v` — 13 run, 12 passed, 1 errored: `test_capability_snapshot_reflects_admin_scope_without_granting_reader_access` timed out while waiting for the local test API response. The server logged a client connection-aborted error. It is not attributed to this endpoint change; the exact cause remains unverified.
- An initial direct-script invocation, `python tests/test_exchange_workstation_phase2.py -v`, exited 1 because script execution did not put the repository root on `sys.path`; no test ran. The successful unittest-discovery commands above supersede that invocation for the relevant cases.

All test commands ran from the disposable copy, not the source checkout. Tests used fake credentials and mocked Delta REST transports; no network request or live execution was made. The broader-group timeout remains a separate validation limitation.

### First-run administrator path revalidation — 2026-12-11

The local browser setup API was revalidated in a separate manifest-covered
copy at `C:\Users\Admin\Projects\quantengine-first-run-validation-20261211`.
With Python 3.12.10, `python -m unittest discover -s tests -p
test_local_first_run_setup_phase1.py -v` ran 11 tests and passed all 11 in
14.376 seconds. It exercised empty-database setup status, one-time browser
administrator creation, subsequent login, rejected second bootstrap, password
policy, local auth-store startup without manual SID inputs, local setup
availability, and graceful-stop/lock test helpers. The `node
tests/dashboard_local_readiness_smoke.js` UI checklist smoke passed on Node
v24.19.0. These are isolated tests; no account was created in the user's
LocalAppData database.

The user's screenshot showed the sign-in controls and a failed sign-in. That
is consistent with setup status reporting an existing administrator, but the
screenshot does not capture `/api/workstation/v1/setup/status`; therefore the
actual selected operator database state and the cause of the authentication
failure remain unverified. The supported diagnostic is the boolean
`initial_admin_required` returned by that loopback route. If it is `True`, the
dashboard offers the one-time browser setup form. If it is `False`, the
configured database already contains an operator and the UI shows normal
sign-in; do not delete or edit the database to force setup. Preserve it and
use a separately reviewed recovery procedure if the administrator credentials
are unavailable. No user-local database or credential material was inspected.

### Incomplete exported-folder startup guard — 2026-12-11

The PowerShell launcher already checks for the required source tree before
starting. The direct Python entrypoint now performs the same preflight for
`main.py`, `config/settings.py`, the PAPER runtime entrypoint, and the
workstation API before importing or initializing runtime services. Running
from an incomplete ZIP/export folder now stops with the missing relative
paths and directs the operator to the full repository and
`start_quantengine.ps1`, instead of failing later with an import traceback.
The guard does not search for or switch to another checkout automatically.

A focused isolated subprocess regression check verifies that a mock export
missing `config/settings.py` fails before application imports with the
actionable message. The full administrator database, running local service,
or browser login are not touched by that check.

### PAPER Trade checkpoint comparison — 2026-12-11

The PAPER Account workspace now compares each attached runtime's current
serialized Trade state, including open-trade presence and all serialized Trade
fields, with the last completed-candle state returned by the lifecycle store's
integrity-checked `load_state()`. The comparison runs under the runtime's
candle/checkpoint lock and reports per-instrument `MATCH`, `MISMATCH`,
`NOT_PERSISTED`, or `UNAVAILABLE`; it includes current and persisted trade and
strategy IDs plus changed field names. The UI does not repair a mismatch or
resume a halted lifecycle. This is persistence consistency visibility, not
reservation accounting, broker reconciliation, cryptographic integrity, or
crash/power-loss durability.

Validation on the repository Python 3.12.10 environment:

- `python -B -m unittest tests.test_paper_runtime_h3_lifecycle.TestPaperRuntimeH3Lifecycle.test_fill_is_captured_and_restored_from_sqlite -v` — 1 passed. It checks the empty checkpoint, a filled Trade, restored identity, and detects an injected stop-loss difference without changing lifecycle persistence.
- `node tests/dashboard_paper_account_smoke.js` — passed. It confirms the read-only per-instrument comparison is rendered from the workstation snapshot.

The live PAPER service was not restarted, and its database was not read or
modified for this feature validation.

### Trading Terminal processed-candle chart — 2026-12-11

Trading Terminal now embeds the existing bounded candlestick renderer using
the authenticated snapshot's `processed_closed_candles` series. The identical
chart remains available in Market Intelligence. The display is limited to
finite, internally consistent bars that the PAPER runtime reports as
successfully processed; it labels the series volatile and does not imply
provider authenticity, missing-interval completeness, or persistent history.
No candle source, runtime processing, or strategy logic changed.
The focused checks `node tests/dashboard_candle_chart_smoke.js` and
`node tests/dashboard_paper_account_smoke.js` passed; the former also verifies
that Trading Terminal calls the shared chart renderer. This validates the
rendering contract against synthetic harness data, not a user's current live
feed or browser session.

### Authenticated workstation snapshot refresh — 2026-12-11

After sign-in, Overview and Trading Terminal refresh their authenticated
workstation snapshot every 15 seconds. Polling pauses while the browser tab is
hidden and when the operator navigates to another workspace; this avoids
replacing form controls while configuration or research work is in progress.
Sign-out or a server-revoked session stops polling, and stale in-flight
responses are discarded. If navigation changes while a refresh is in flight,
the data snapshot may update but the newly selected workspace is not rerendered;
this protects unsaved form edits. The Refresh button remains available for a
manual snapshot update. This is a UI snapshot refresh only; it does not restart
the engine, replay candles, or submit execution requests.

Validation: `node tests/dashboard_candle_chart_smoke.js` checks the bounded
poll interval, authenticated Overview/Trading Terminal scope, tab visibility
handling, sign-out invalidation, and overlapping-request guard. The existing
PAPER-account rendering smoke also passes. Browser polling is verified from
the served page source, not from a separately automated interactive session.

### Research Lab direct history refresh — 2026-12-11

Research Lab now exposes separate **Refresh job history** and **Refresh saved
setups** actions. Each calls its existing authenticated read endpoint and
updates only that section, so an operator can reload diagnostic results or
presets without rebuilding the page and losing an in-progress dataset/date
selection. Job refresh continues to display each run as a separate diagnostic
observation; it does not pool overlapping results or certify OOS independence.
`node tests/dashboard_research_compare_smoke.js` passed and asserts both
controls call the corresponding backend routes.

### Applying a saved market-data profile — 2026-12-11

Market Data saves the selected read-only transport, symbol list, and explicit
candle-age limit as a local next-launch profile. The profile is loaded by
`scripts/run_local_paper.py` before the PAPER runtime is constructed. An
`EngineLifecycle.restart()` stops and starts the already-constructed engine;
it does not reload the launcher profile or rebuild the transport factory.
After saving an enabled profile, stop the local PAPER process with the
repository's `stop_quantengine.ps1` and launch it again with
`start_quantengine.ps1`. The dashboard explains this full-process restart
requirement before and after save, so an operator does not mistake an
engine-only restart for profile application. The setting remains
operator-selected; no transport, symbol, or freshness limit is enabled
automatically. This profile configures public market data only and does not
enable exchange order writes.

Validation: `node tests/dashboard_local_market_profile_smoke.js` checks the
selector and confirms both the persisted-state and successful-save messages
explain the process restart boundary. This validates the UI contract, not a
running feed or provider continuity.

### Trading Terminal instrument selector — 2026-12-12

Trading Terminal now provides an **All instruments** selector populated from
the authenticated workstation snapshot. Selecting an instrument filters its
feed status, processed closed-candle table and chart, current signals, latest
candidate rejections, PAPER intent snapshots, and open positions together.
The selected chart still reads only the bounded in-memory processed-candle
series; the selector does not create or admit market data, change strategy
evaluation, or submit orders. If a selected instrument disappears from a later
snapshot, the view returns to **All instruments** rather than retaining an
empty stale selection.

Focused validation on Node.js v24.19.0:

- `node tests/dashboard_terminal_instrument_smoke.js` — passed; verifies the
  actual selector choices, selection change, and filtering across every
  Trading Terminal data table and the chart renderer.
- `node tests/dashboard_candle_chart_smoke.js` — passed; verifies filtered
  rendering remains limited to valid closed candles.
- `node tests/dashboard_paper_account_smoke.js` — passed; adjacent account and
  performance rendering remains intact.

These synthetic dashboard checks validate UI data selection, not live feed
quality, the user's browser session, or PAPER execution. The currently running
local backend was left untouched and its diagnostic reports that a full
process restart is required to load newer runtime source files.

### Trading Terminal volume panel — 2026-12-12

The selected instrument's processed-candle chart now includes an aligned volume
panel when every displayed candle supplies a finite, nonnegative volume value.
Zero volume remains zero; missing, malformed, negative, or non-finite volume is
not replaced with an estimate, and the panel is omitted with an explicit
unavailable message. Volume comes from the same bounded in-memory processed
candles as OHLC and does not trigger additional data requests or alter strategy
inputs.

`node tests/dashboard_candle_chart_smoke.js` verifies reported-volume rendering,
zero-volume handling, and the missing-volume label. This confirms the display
contract using synthetic fixtures only; it does not establish the provider's
volume semantics or feed completeness.

### Trading Terminal supported indicator snapshots — 2026-12-12

The authenticated workstation snapshot now exposes the latest already-computed
values from each active runtime's `PipelineContext.indicators` cache. Trading
Terminal displays each value with its instrument, canonical instrument ID,
strategy ID, cache sample count, status, and latest candle timestamp when the
runtime provides it. The current pipeline registers EMA(20/50/200), ATR(14),
ADX(14), and RSI(14); the UI only renders cache entries actually exposed by a
runtime. Empty or non-finite results are marked unavailable. The dashboard does
not recalculate indicators or use this view to influence entry, risk, or exit
decisions.

Validation:

- `python -B -m unittest tests.test_paper_workstation_readonly.TestPaperWorkstationReadOnly.test_indicator_snapshot_is_detached_and_instrument_scoped -v` — 1 passed; covers multiple instruments, identity, invalid/missing values, and detached results.
- `node tests/dashboard_terminal_instrument_smoke.js` — passed; confirms indicator rows filter with the selected instrument.
- `node tests/dashboard_candle_chart_smoke.js` and
  `node tests/dashboard_paper_account_smoke.js` — passed as adjacent UI checks.

These checks use synthetic runtime/cache data. They do not verify the running
laptop's indicator values or market-data provenance.


### Persisted market-data journal status — 2026-12-12

The Market Data view now shows read-only metadata for the raw provider-candle
and normalized-event journals exposed by the selected transport. It reports
file presence, the current writer's append count, and file size. The backend
reads journal metadata only; it does not scan or validate journal contents.

When the REST transport is not selected, the panel reports that journal status
is not configured or not exposed. This is expected with the default disabled
profile. The panel does not enable a transport, replay historical rows into
strategy evaluation, establish provider authenticity, or prove OS-crash or
power-loss durability. The values are diagnostics from the current process and
are not an integrity certificate.

Validation: the two focused `PaperWorkstationReadOnly` tests passed, and
`node tests/dashboard_market_storage_smoke.js` passed. These checks use a
temporary synthetic journal and static dashboard data; they do not inspect or
modify the running laptop's market-data files or process.


### Capability Map research inventory status — 2026-12-12

The Capability Map now distinguishes implementation from current local data
availability for the read-only historical archive and candle-dataset inventory.
The inventory is classified as implemented with limited scope, while its runtime
availability still reflects whether supported local data is present. Its data
readiness remains `UNVERIFIED`; bounded summaries and cache metadata do not
establish source authenticity, complete lineage, OOS independence, or an edge.
This remains separate from authenticated diagnostic backtest jobs, which are
also explicitly unverified and diagnostic-only.

A regression test covers both available and unavailable inventory snapshots.
It does not validate historical results, data lineage, or research performance.


### Research Lab rolling-fold diagnostics — 2026-12-15

The authenticated Research Lab now supports a fixed-strategy rolling
walk-forward diagnostic over the selected local candle dataset. Each train and
test replay receives fresh mutable PAPER/backtest state. Test folds remain
independent report rows. Overlapping windows expose repeated ranges and
explicit exposure-sum semantics; they do not produce unique pooled trade/P&L
totals or a combined equity curve. Step gaps are reported as omitted ranges.
This is a diagnostic partition, not parameter fitting or confirmatory OOS
evaluation. Dataset authenticity, complete outcome-boundary independence, OOS
independence, and profitability remain unverified.

Focused service tests (24), authenticated API tests (10), and the Research Lab
dashboard smoke check passed on 2026-12-15. The full suite and an owner-laptop
browser run were not performed for this increment.
