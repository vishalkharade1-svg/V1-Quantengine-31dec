# Local PAPER Workstation Contract

**Status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

The local workstation is an observational interface around the existing PAPER
runtime. It is separate from `ControlApiServer`: it has no lifecycle handle,
control verbs, operator-auth object, or mutation route. It binds only to
`127.0.0.1` and requires the separately configured
`PAPER_MONITORING_TOKEN` for `/api/workstation`. The data-free static shell is
served at `/dashboard`; this follows the existing local dashboard-shell
convention. No API data is embedded in that shell. API responses set
`Cache-Control: no-store`, are created as JSON snapshots, and are not sourced
from browser storage.

## Launch and access

From PowerShell, set a fresh local token in the launching process and invoke
`python scripts/run_local_paper.py`. The launcher forces PAPER mode, clears
broker and control tokens without displaying them, disables the Control API
and remote gateway, and enables only this monitoring service when the separate
monitor token is non-empty. Open `http://127.0.0.1:8788/dashboard` and enter
the token. The token stays in JavaScript memory and the input element until
the tab is closed or reloaded. The launcher does not start an authenticated
operator session.

The shell is responsive and contains thirteen workspaces, including the
original Overview, Market Intelligence, Strategy Lab, Research Lab,
Performance Analytics, Risk Centre, Data Centre, Audit & Evidence, System
Operations, and Capability Map. It
renders data only from the workstation API; missing data is labelled
UNAVAILABLE with the service reason. It does not synthesize prices, trades,
charts, or performance results.

## Read-only response contract

`GET /api/workstation` returns a top-level `mode` and observation timestamp,
plus separate workspace entries. Each supported entry has
`availability` (`AVAILABLE` or `UNAVAILABLE`), `observed_at`, `source`,
`reason`, and detached `data`. The payload reuses the existing read mappers
for health, runtime, market/subscriptions, strategy registry/policy, risk,
positions, completed trades/performance, and PAPER order intents. Full
confirmatory research results remain unavailable because no experiment-result
registry, walk-forward service, or OOS certification service is wired to this
PAPER runtime. A metadata-only archive inventory is described below and is
not a research-result service. Local diagnostic backtests are a separate
bounded local-cache action and do not qualify as confirmatory research results.

The Research Lab also includes a metadata-only catalog of supported
`gate-a-raw-v1` JSON files beneath the repository's fixed `data/history`
directory. It reports filename, observed file hash and size, declared symbol
and timeframe, row and timestamp counts, duplicate timestamps, estimated
interval gaps, and observed timestamp coverage. It never returns raw candle
rows. Every row is labelled `UNVERIFIED_LOCAL_CACHE`; hashes are not provider
signatures, timestamp gap estimates are not continuity proof, and the catalog
does not establish source authenticity, experiment-history independence,
OOS eligibility, or a trading edge. Unsupported schemas and unreadable or
changing files are counted rather than interpreted as valid datasets.

Lifecycle diagnostics are provided by `PaperLifecycleStore.diagnostics_snapshot`.
They read unresolved/rejected order and candle status, a bounded list of
allowlisted event metadata, database `quick_check`, schema version, and the
writer lease summary without calling recovery validation or changing state.
The API intentionally omits raw trade/account/policy JSON, writer owner ID,
operator authentication data, and secret-like event fields. Unresolved states
remain unresolved. Dashboard visibility is not operator authorization to
resolve a record.

The capability map labels currently available read surfaces
IMPLEMENTED_LIMITED, missing runtime data UNVERIFIED, confirmatory research
PLANNED, local diagnostic backtesting IMPLEMENTED_LIMITED only when its
authenticated local-development service is wired, and
control/live/shared-portfolio surfaces BLOCKED. It reports source
references and limitations; `last_verified_at` is null because dashboard
rendering is not a verification event. These labels describe the monitoring
surface only and do not claim production capability or readiness.

## Security and limitations

The monitoring server accepts only GET data requests and returns 405 for
POST, PUT, PATCH, and DELETE. It does not add CORS support, log request
headers, start a broker, or provide retry, cancellation, control, or recovery
operations. The shared Control API implementation and its authentication
rules remain unchanged; the local launcher explicitly disables it.

The server constructor refuses a process configured as LIVE without PAPER
mode and refuses any active runtime whose broker engine is not explicitly
`dry_run=True`. The configured local entrypoint creates this listener only
around the existing PAPER `RealTimeEngine` lifecycle.

This is a same-user local monitoring boundary, not a hardened multi-user
security boundary. The implementation does not establish OS-crash or
power-loss durability, verified data-feed completeness, exchange-session
correctness, OOS independence, profitability, or live safety. An absent or
unavailable service is shown as unavailable rather than healthy by default.

## Operator presentation and evidence dimensions

Overview and Market Intelligence present engine lifecycle, subscription
state, received/delivered event counts, reconnect attempts, last event time,
and reported processed-bar counts as separate observations. A running engine,
an enabled subscription, and a connected monitoring API do not establish that
valid candles were admitted or that a strategy executed. Account values are
labelled as runtime-reported; currency and reconciliation are not inferred
when the source does not expose them. Market Intelligence draws a chart only
from the runtime's genuine, bounded processed-candle series described below;
it does not synthesize candles or certify their source.

Capability records preserve the existing inventory status and add independent
implementation, verification, runtime-availability, and data-readiness
dimensions. `EMPTY` means no observations are present; `STALE` is used only
when previously received events exist while the subscription reports a
degraded state. Readiness remains `UNKNOWN` when the snapshot cannot establish
it. These dimensions describe the monitoring evidence only.

Structured views are primary. Full JSON snapshots remain behind explicit
developer-details expansions. Local diagnostic backtests are shown separately
from confirmatory research; OOS independence remains NOT ESTABLISHED.

## Current workspace additions — 2026-11-29

The static shell now presents thirteen workspaces. In addition to the original ten named above, it includes Trading Terminal, PAPER Account, and Exchange Connections. These are read-only evidence views over the same `/api/workstation` snapshot. They do not add order submission, capital mutation, research execution, or exchange credential operations.

The Audit & Evidence view supports client-side filtering of the currently loaded lifecycle-event snapshot by date, runtime, event type, and free-text match. Events with missing or malformed timestamps are excluded when a date bound is selected. Operator attribution remains UNAVAILABLE because the lifecycle snapshot does not expose an authenticated operator field. The filter does not query older events or change server authorization and retention behavior.

## Research archive file inventory — 2026-11-29

The Research Lab reads the top-level `research/results` directory and returns a bounded-shape inventory of regular `.json` and `.jsonl` files: file name, byte size, local filesystem modification time represented in UTC, and SHA-256 of the bytes read. The monitoring endpoint does not return artifact contents. Symlink/reparse entries, non-regular files, and other file types are omitted; unreadable or changing files are counted and make the inventory incomplete.

The Trading Terminal now also receives a role-protected snapshot of the
currently exposed pipeline signals. This is ephemeral current-state telemetry,
not a historical signal log, and it cannot submit or authorize an order.
Where a current `DecisionEngine` rejection list is available, the same
snapshot includes at most 25 recent candidate rejection diagnostics per
instrument. This list is in-memory and may be replaced or cleared by later
evaluation; absence does not prove that no earlier candidate was rejected.
Market snapshots and signals are serialized from the engine's private runtime
pipeline and returned only as detached JSON-safe values. The UI labels local
closed-candle receipt time separately from the provider candle timestamp and
shows freshness-gate enablement and gate-rejected-candle counts where the
runtime exposes them. The lifecycle event snapshot still has no authenticated
operator attribution; a separate `security.read` audit view is described below.

The PAPER runtime retains at most 120 successfully processed closed candles
per active instrument in volatile memory for the Market Intelligence and
Trading Terminal tables. A candle is recorded only after the existing intake
gate (when configured) and `run_candle` both return successfully. The field
`freshness_gate_enabled` reports configuration state; it is not proof of
provider authenticity or interval continuity. These rows are not persisted and
are lost on restart.

Market Intelligence renders a responsive candlestick view from these same
volatile rows and retains the exact-value table below it. The chart filters
non-finite or internally inconsistent OHLC rows and displays at most the last
120 accepted rows per active instrument. It labels the view as in-memory and
reports freshness-gate configuration separately. The chart does not establish
provider authenticity, complete interval delivery, exchange-session
correctness, durable history, OOS independence, or a trading edge.

The Data Centre also shows at most 50 most recent in-memory candle-gate
decisions per active instrument. The current decision record has no timestamp;
the table therefore labels only retained order, result, reason codes, symbol,
and source label. It is diagnostic evidence for the configured PAPER intake
gate, not a completeness history, provider-identity check, or durable audit log.

This is an archive-file inventory only. `UNVERIFIED_ARCHIVE` does not mean the artifact is valid, authentic, reproducible, independent, or profitable. A hash is a fingerprint of observed bytes, not a signature. Filesystem timestamps are not source timestamps. The inventory does not create an experiment registry, validate dataset lineage, certify OOS evidence, or establish an edge. The research results remain read-only and are never regenerated by this view.

## Separate authenticated workstation application API — 2026-11-29

The opt-in `core/monitoring/workstation_application_api.py` service is a
separate loopback server on `127.0.0.1` (default port 8789) with the versioned
`/api/workstation/v1/` namespace. It does not add methods or routes to the
GET-only `/api/workstation` monitoring surface and does not use the legacy
Control API or remote gateway. It reuses `PaperOperatorAuth` for login,
hashed bearer-session validation, expiry, revocation, lockout, and security
audit events. The raw session token is returned only in the successful login
response and is held in browser memory only.

The server maps `PAPER_RESOLVER` to `READ_ONLY_OPERATOR` and `PAPER_ADMIN` to
`RESOLVER_ADMIN`. These mappings are explicit and grant read/configuration
permissions. In the opt-in local-development profile only, the authenticated
administrator additionally receives `research.run` for bounded local-cache
diagnostic backtests. No existing source role maps to `RESEARCH_OPERATOR` or
`PAPER_OPERATOR`.
`paper_order.*`, capital, lifecycle-resolution, credential, connection
activation, and `live_order.submit` permissions remain disabled and denied.
The diagnostic backtest endpoint does not mutate runtime account, trade,
policy, strategy-status, or exchange state. The app API is disabled by default;
enabling it requires a provisioned `PAPER_OPERATOR_AUTH_DB` and the explicit
`PAPER_WORKSTATION_APP_API_ENABLED=True` setting.

The dashboard integrates through the app API for session identity,
permissions, the permission-filtered `/overview` snapshot, and local diagnostic
backtest jobs/results. The API checks
the loopback Host and exact dashboard Origin, has no cookie authentication or
CORS credential support, rejects query parameters and malformed/oversized
JSON, and emits correlation IDs and availability metadata. Existing
operator-auth audit records capture login outcomes and app API denials without
passwords or tokens. The local transport is plain HTTP over IPv4 loopback; it
is not for remote use and does not provide encryption against a privileged
same-host observer.

## Operator authentication audit display — 2026-12-01

Audit & Evidence connects to the existing authenticated `/security` endpoint
only when the server-granted permission set contains `security.read`. The
endpoint returns only event ID, event type, operator ID, role, and event time;
the dashboard presents at most the newest 100 records and does not render
`details_json`. A role without `security.read` receives an explanatory
restricted state without an API request. This limited authentication event
view does not add lifecycle operator attribution or expose secrets. The
Capability Map marks the feature `IMPLEMENTED_LIMITED` only when the
authenticated request has the required permission.

The local launcher clears `PAPER_OPERATOR_AUTH_DB` unless the app API is
explicitly enabled and the database path is supplied. It does not create
default accounts. No economic workflow or app-level mutation permission is
activated by this integration.
