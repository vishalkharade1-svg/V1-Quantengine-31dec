# Local Diagnostic Backtests

**Status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

## What the Research Lab can run

The authenticated Research Lab offers one asynchronous diagnostic replay at a
time through the existing canonical `Backtester`. The job uses a newly
constructed `InstitutionalPipeline`, `TradeSimulator`, and `Account`; it does
not reuse the running PAPER account, current PAPER positions, exchange feed,
or broker route. The application remains in PAPER mode and no order is sent.

The operator chooses a local `gate-a-raw-v1` candle cache by the SHA-256 shown
in the local dataset catalog and selects an inclusive UTC calendar date range.
The server converts the end date to an exclusive next-day boundary. It reads
only from the fixed repository `data/history` directory. Request bodies cannot
provide paths. Before replay, the service reopens and hashes the file, checks
that it is a regular non-reparse file of at most 32 MiB, validates the schema,
requires 2–100,000 rows, checks supported timeframe and symbol syntax, and
rejects malformed, duplicate, out-of-order, or invalid timestamps. The
canonical `CandleBuilder` then validates OHLCV values; fewer than two valid
candles inside the requested window are refused.

The Research Lab fetches its strategy choices from the backend. The current
executable list contains only the built-in InstitutionalPipeline stable
strategy ID, because that is the only strategy with an explicit canonical
diagnostic replay adapter. Other strategy registry entries are metadata and
are not treated as executable code. The selected ID is submitted explicitly;
the backend rejects IDs without a supported replay implementation. Before
queueing and again before replay, it requires the active policy authority to
resolve an explicit strategy definition and saved selected target. It
serializes a run against policy changes with the manager's existing re-entrant
lock. If no target is saved, the API refuses the run; it does not infer one
from legacy bounds, write a target, register/activate the strategy, or change
its status.

## Add a local dataset

In Research Lab, an authenticated local PAPER administrator can select a
`gate-a-raw-v1` JSON file from the workstation and choose **Validate and add
dataset**. The request requires a separate source-review confirmation. The
file is limited to 32 MiB; its UTF-8 JSON must have a supported symbol and
timeframe, 2–100,000 strictly increasing unique timestamps, and no duplicate
JSON object keys. The server stores the exact selected bytes under a
SHA-256-derived filename in the repository `data/history` directory. It never
accepts a path from the browser, overwrites an existing cache, fetches a
provider, or changes strategy configuration. An identical existing dataset is
reported as already present. If the fixed cache directory is absent, an
explicit import creates it before publishing the dataset.

The file hash identifies the imported bytes only. The UI continues to mark the
dataset `UNVERIFIED_LOCAL_CACHE`; source authenticity, continuity outside the
returned rows, candle finality, and research independence remain unverified.
The canonical replay performs its existing candle validation again before it
uses the dataset. Keep source files and any original export separately if
byte-for-byte archival provenance matters.

## Access and job lifecycle

The API remains loopback-only, uses the existing bearer session, exact
dashboard Origin check, CSRF protection, and audited `PAPER_ADMIN` action. The
`research.run` permission is added only to an authenticated administrator in
the explicitly enabled local-development profile. Read-only resolvers cannot
start jobs or access their results. The request requires an explicit
diagnostic confirmation and has no strategy-activation or trade-management
fields.

The service accepts one pending/running job, retains at most 100 job summaries,
and stores them atomically under the current user's
`%LOCALAPPDATA%\QuantEngine\research\backtests`. It stores the dataset hash,
file label, strategy/policy version metadata, date window and summary metrics
in the job history. A completed canonical replay also writes a separate
job-ID-linked result JSON containing the closed-trade rows, fee/slippage and
funding fields, and realized equity points. The artifact is atomically
replaced, bounded to 64 MiB, and its SHA-256 is recorded in the job entry and
checked when the authenticated result endpoint reads it. Detail artifacts
follow the existing 100-job history retention when a summary is evicted. Raw
candle rows are not copied into the report. An unfinished job is marked
`INTERRUPTED` on the next service startup. There is no automatic retry, resume,
or OS-crash durability claim.

## Saved diagnostic setups

Research Lab can save a named diagnostic setup containing the stable
executable strategy ID, dataset SHA-256 and label, UTC window, strategy
definition version, policy version, and selected `0.5:N` target observed at
save time. Saving a setup does not start a replay or change any strategy or
policy. Names are unique without case sensitivity, and the local catalog is
limited to 100 entries. Each save, run, and deletion requires a separate
authenticated `PAPER_ADMIN` action and an explicit confirmation.

Running a saved setup re-resolves the current strategy definition and active
policy. It is refused if the strategy version, policy version, or selected
target no longer matches the saved references. The setup does not silently
follow a later strategy or policy update; save a new setup after reviewing the
change. Deleting a setup removes only that reusable preset and does not delete
backtest job history or result artifacts. The local JSON catalog is atomically
replaced; if the existing catalog is malformed or unsafe, it is preserved and
the service blocks catalog reads and updates rather than replacing it.

## Rolling walk-forward diagnostics

Research Lab also offers a separate rolling-fold diagnostic. It uses the same
backend-listed fixed strategy, explicit saved policy, local hash-bound dataset,
and UTC date window as a single replay. Enter positive whole-number counts for
the train window, test window, and step. The service requires at least two
complete test folds and applies bounded fold/exposure limits before queueing.
Each train and test execution is constructed with a fresh account, simulator,
pipeline, and event bus. This is a fixed-strategy rolling replay; it does not
fit or select strategy parameters.

When test windows overlap, Research Lab reports each fold separately and labels
any sums as exposure sums. It withholds unique pooled trade/P&L totals and does
not create a combined equity curve. A step larger than the test window leaves
omitted ranges visible in the report. Fold-end open-position status is shown;
an open position is censored for independent aggregation. These diagnostics do
not establish source authenticity, complete outcome-boundary independence,
OOS independence, reproducibility, or a trading edge.

## Result interpretation

All jobs are marked `DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE`. The observed
hash identifies bytes, not their source. A syntactically valid time series
does not prove complete interval continuity, provider authenticity, exchange
session correctness, canonical instrument identity, complete experiment
history, freeze-before-evaluation, fully pinned reproducibility, label/outcome
boundary independence, OOS independence, or profitability. Do not use these
results as confirmatory OOS evidence or as evidence of a trading edge. The
local catalog's separate metadata limitations continue to apply.

## Operator steps

1. Start the application with the existing `start_quantengine.ps1` PAPER-only
   launcher and sign in as the local PAPER administrator.
2. Open **Research Lab** and review the dataset metadata and its
   `UNVERIFIED_LOCAL_CACHE` status.
3. Select one of the backend-listed executable strategies, the dataset and UTC
   date window. The current strategy list contains only InstitutionalPipeline.
   Confirm the diagnostic-only notice and choose **Run diagnostic backtest**
   for a single replay, or enter train/test/step bars and choose **Run rolling
   walk-forward diagnostic** for separate fold reports.
4. Refresh or remain in Research Lab to see job status and summary metrics.
5. For a completed canonical replay, choose **View trade detail and equity**
   to inspect closed trades, the realized equity curve and the drawdown derived
   from that curve. Entry and exit times are shown as UTC ISO timestamps with
   the original epoch values alongside them. Export trade rows as CSV or the
   full report as JSON; exports retain the original epoch values.
   Injected/test runners that return metrics only do not advertise detail.
6. To compare two completed saved runs, select **Include in side-by-side
   comparison** on exactly two job summaries and choose **Compare selected runs
   (2)**. The view shows only common finite numeric summary metrics and the
   B-minus-A difference. It does not combine trade rows, equity curves, capital
   paths, or overlapping exposures; each run remains a separate
   `DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE` observation. The comparison is not
   OOS evidence, an independence claim, or a profitability result.
7. If the API says the strategy policy is unavailable, stop. Use the separate
   authenticated strategy-configuration workflow only if the owner intends to
   explicitly select a target. This backtest feature never supplies that
   selection.
8. To reuse a setup, enter a name and separately confirm **Save diagnostic
   setup**. Review the stored strategy, policy, target, dataset hash, and dates
   in **Saved diagnostic setups**. A run and deletion each require their own
   confirmation. These are local convenience presets, not frozen experiment
   plans or independent evidence; the referenced dataset remains
   `UNVERIFIED_LOCAL_CACHE`.

The focused tests cover local hash/schema/window validation, duplicate-time
rejection, missing-policy refusal, canonical backtester replay with an
isolated test policy authority, result-artifact persistence and hash checking,
local-admin API access, and read-only-role denial. They do not establish
provider authenticity, OOS independence, performance, laptop browser rendering,
or live readiness.

## Saved setup validation — 2026-12-10

In the disposable checkout
`C:\Users\Admin\Projects\quantengine-saved-research-setups-validation-20261210-223000`
with Python 3.12.10, the exact focused command
`python -B -m unittest tests.test_local_diagnostic_backtest_service tests.test_workstation_research_backtest_api -v`
passed 31 tests in 17.723 seconds. Coverage includes setup persistence and
reload, strategy/policy version drift refusal, malformed target rejection
without rewriting the saved file, failed atomic replacement, separate job
history, authenticated API save/run/delete and resolver denial. The UI command
`node tests/dashboard_research_compare_smoke.js` passed; it checks separate
confirmations and the saved-setup API request shapes in the dashboard harness.
These are unit/API/UI-harness results, not an owner-laptop browser run.

## Rolling-fold implementation validation — 2026-12-15

The Research Lab now accepts an explicitly confirmed rolling walk-forward
request with positive whole-number train/test/step candle counts. The server
requires at least two complete folds and caps total repeated test exposure at
100,000 bars. The result is stored as a distinct analysis type with separate
fold rows, repeated and omitted test-range metadata, and explicit aggregation
semantics. For overlapping windows, unique pooled totals are `null`; exposure
sums are labeled, and the report contains no combined trade list or equity
curve. The UI exposes saved per-fold details and a JSON report download.

On 2026-12-15, direct isolated `unittest` runs passed 24 service tests and 10
authenticated API tests, including a real synthetic overlapping-fold replay.
The dashboard research comparison/export smoke check passed and parsed the
inline scripts. These focused checks do not establish OOS independence, a
trading edge, provider authenticity, or an owner-laptop browser result.

The canonical manifest generator wrote 2,863 entries and strict verification
reported `MANIFEST_PASS (0 problems)`. `git diff --check` passed for the
tracked files changed by this increment (`BUILD_MANIFEST.sha256` and
`core/monitoring/dashboard.html`). A repository-wide `git diff --check` was
also attempted and reported trailing whitespace across numerous other already
modified files outside this increment, including broker/runtime files; those
were left untouched. These focused checks do not establish crash durability,
provider authenticity, OOS independence, or a trading edge.
