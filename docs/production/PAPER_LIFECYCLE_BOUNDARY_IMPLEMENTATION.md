# PAPER Lifecycle Boundary Implementation

**Status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

This note records the scoped lifecycle-boundary implementation. It does not
claim a same-process security boundary against arbitrary Python code using
reflection, nor OS-crash or power-loss durability.

## Supported persistent PAPER hosts

- `RealtimeEngine` creates a per-instrument `PaperRuntime` only when a
  lifecycle-store directory is configured. Its public `registry` and `runtimes`
  properties return snapshots; `stop`, retirement, and failed initialization
  release opened lifecycle writers.
- `PaperRuntime` requires a lifecycle-store path. It owns a fresh
  `TradeSimulator`, uses a `PaperRuntimeLifecycle` coordinator, releases the
  writer on retirement, and exposes read-only engine, pipeline, ledger,
  current-trade, account, and store snapshots.
- `PaperTradingEngine` requires its own lifecycle-store path and owns its
  simulator. A supplied simulator, legacy JSON state path, or missing store
  is refused. `GatedPaperTradingEngine` inherits this requirement.
- A dry-run `BrokerEngine` cannot be constructed without its PAPER lifecycle
  coordinator. Its public PAPER reads are detached; its execution methods are
  reached through the owner runtime.
- `VerifiedPaperRuntime` is an in-memory zero-quantity candle/fill diagnostic
  sink, not a persistent Trade lifecycle host. It is not covered by the
  SQLite writer lease and must not be treated as a persistent PAPER account.

## Public reads and mutation boundary

Public Trade, account, registry, simulator, pipeline-registry, and lifecycle
store reads return detached snapshots. Coordinator store access is also a
snapshot. Supported candle, close, and lifecycle writes run through their
owning runtime and the SQLite store's `BEGIN IMMEDIATE` transaction with an
epoch check. A standalone PAPER broker or feed-driven PAPER engine without
the required owner/store contract fails closed.

These checks govern supported application interfaces. Python does not provide
object-capability security against arbitrary code running in the same process;
private implementation objects remain reachable to reflective or deliberately
unsupported code. Deployment isolation and filesystem ACLs remain necessary.

## Trade opening baseline and migration

Lifecycle schema v3 adds `positions.origin_json`. New fills record a versioned
opening baseline for Trade ID, strategy and metadata/policy version references,
policy capture ID, canonical setup/instrument identity, direction, entry time
and opening economics. Later lifecycle updates validate the stored Trade
snapshot against that baseline.

Migrations from v1/v2 create non-overwriting, hash-verified SQLite backups
before advancing the schema. Existing rows are not assigned guessed baselines.
Rows with no trustworthy opening baseline remain in the database but fail
closed during lifecycle validation and require operator review. No accounting
state is reconstructed.

## Authentication and unresolved records

Windows operator authentication requires explicit
`PAPER_OPERATOR_AUTH_OWNER_SID` and `PAPER_OPERATOR_AUTH_ALLOWED_SIDS`.
The configured owner has directory administration rights; runtime principals
receive database/sidecar access without ACL or ownership modification rights.
Missing or unsafe identity/ACL configuration remains fail-closed. A separate
production runtime SID was not available for this validation.

Unresolved lifecycle records remain blocked. No operation in this change
creates inferred fills, closes, P&L, capital releases, or automatic retries.

## Verification boundary

Focused tests cover detached views, lifecycle restore, writer-epoch rejection,
and v1-to-v3 migration. The full suite was not run. No application startup,
live route, broker access, frozen artifact builder, or crash/power-loss test was
performed. The Phase 33 artifact remains unchanged at SHA-256
`D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`.

### Local PAPER implementation validation — 2026-11-27

All tests below ran in the disposable checkout
`C:\Users\Admin\Projects\quantengine-paper-implementation-validation-20261127-200000`,
not in the preserved source working tree. Its session guard reported no test
created files and no restoration actions.

- `python -m pytest tests/test_paper_operator_auth_phase1d.py tests/test_api_server_9pf.py -q` — 47 passed.
- `python -m pytest tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py tests/test_paper_lifecycle_writer_fencing_phase1d.py tests/test_paper_runtime_boundary_certification.py -q` — 47 passed, 23 failed, including six parameterized subtest failures. The observed failures include legacy assertions against removed private SQLite access, no-store engine construction, and hand-built lifecycle records missing the required opening-origin fields. This group does not establish broad regression compatibility.
- `python -m pytest tests/test_paper_policy_lifecycle_store.py::test_closed_paper_engine_cannot_reenter_and_releases_writer_lease -q` — 1 passed. It confirms a closed engine rejects candle re-entry and releases the SQLite writer lease for a replacement engine.

The last focused lifecycle test was added to characterize the normal shutdown
boundary. Its first isolated attempt had an incomplete candle fixture and
failed before reaching the assertion; after supplying OHLC values the test
passed. The test fixture was corrected, not the runtime policy.

The broad `git diff --check` on the source worktree reports 7,196 whitespace
diagnostics across pre-existing modified files, including full-file CRLF-style
lines in `core/live/broker_engine.py`. No broad normalization was attempted.

### Compatibility follow-up — 2026-11-27

The initial 47-pass/23-failure lifecycle run exposed maintained tests using
removed private store access, no-store `PaperRuntime` construction, incomplete
synthetic Trade origin data, and an order fixture without its required setup
and order IDs. Those tests were updated to exercise the supported fenced
contract or explicitly assert that the old unfenced construction is refused.
No application behavior was relaxed. Runtime lifecycle tests query persisted
rows through a separate read-only SQLite connection and explicitly close it.

The focused combined command, run in the disposable validation checkout, was:

`python -m pytest tests/test_paper_operator_auth_phase1d.py tests/test_api_server_9pf.py tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py tests/test_paper_lifecycle_writer_fencing_phase1d.py tests/test_paper_runtime_boundary_certification.py -q`

Result: **111 passed, 6 subtests passed**, with no failures. The session guard
reported 2,822 covered files, no files created by tests, no restorations, and
no problems at test-session start. This is focused evidence only; the
canonical suite was not run and the application was not started.

The repository's aggregate `git diff --check` still fails on 7,196 diagnostics.
Running `git -c core.autocrlf=false diff --check` on the captured preservation
snapshot files in the disposable checkout produced the same 7,196 diagnostics
and exit code 2. This follow-up added no diagnostics. No line-ending
normalization was performed.
