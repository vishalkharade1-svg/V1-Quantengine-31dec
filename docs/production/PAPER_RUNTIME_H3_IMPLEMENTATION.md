# Realtime PAPER Lifecycle Integration — H3 Implementation Record

**Status:** PARTIAL; H3 remains open  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Runtime-policy identity:** NOT APPROVED  
**Policy-freeze implementation:** limited to in-memory per-candle policy/cost capture in the configured realtime PAPER route; no digest or general policy-version system was added  
**OS crash / power-loss durability:** NOT CLAIMED

## Scope and route

This change connects the production `main.py` PAPER startup path to a per-instrument SQLite lifecycle store and adds a coordinator used only by `PaperRuntime`. `BrokerEngine`’s coordinator behavior is gated by both `dry_run=True` and an explicitly supplied coordinator. The `dry_run=False` route does not invoke the coordinator, captured-policy routing, or PAPER D5 behavior. Direct `BrokerEngine` instances without the coordinator retain the existing route behavior.

```text
main.py PAPER startup
  -> build_paper_engine(lifecycle_store_dir=...)
  -> RealTimeEngine._reconcile
  -> unique store path from (exchange, instrument_id, timeframe)
  -> PaperRuntime + PaperRuntimeLifecycle
  -> BrokerEngine(dry_run=True, paper_lifecycle=...)
       reset context
       capture policy and paper CostSpec; persist context + IN_PROGRESS candle
       pipeline (DecisionEngine / RiskEngine use context capture)
       bind accepted order to registry-owned object; persist attempt
       dry-run route with captured policy and costs
       terminalize ordinary refusal or require unresolved halt
       simulate fills / manage Trade / update account
       commit candle and Trade state
```

`RealTimeEngine` and `PaperRuntime` remain constructible without a store path for tests and explicitly volatile callers. Those instances do not receive this coordinator and do not gain H3 persistence/recovery claims. The production `main.py` PAPER branch now supplies `data/runtime/paper-lifecycle`; other direct callers must supply a directory to opt into the lifecycle integration.

## Implemented changes

- `PaperRuntimeLifecycle` captures immutable `TradingPolicy` and `CostSpec` objects after the context reset and before the pipeline. It writes separate TradingPolicy, execution-gate, and PAPER decision-context rows and an in-progress candle before the pipeline runs.
- Before routing, the coordinator requires a registry-owned order with stable setup/order IDs, checks existing policy provenance and any available creation-candle metadata, stamps the capture reference, and opens a persisted same-candle attempt. The route receives that exact registry-owned object. Direct `_route` calls outside an active coordinator attempt are blocked.
- The coordinated dry-run route reads the captured policy for its R:R gates and captured cost object for both post-cost checks and simulated fill economics. Missing or malformed capture data raises into the unresolved lifecycle path; it does not fall back to fresh global values or order costs.
- Every normal return from a coordinated dry-run route leaves the registered intent either filled or is converted to terminal `REJECTED`; the decision and order records receive the same status. A failed registry transition or unsupported outcome is unresolved and halts the runtime. Exceptions mark the decision/candle unresolved when the store remains writable. The coordinator serializes calls per runtime with an `RLock`.
- Canonical coordinated PAPER ignores an opposite signal by itself for an open Trade, even if the captured policy flag is true. Explicit exit action metadata continues through the existing exit path. No emergency overlay was added.
- Realtime store filenames are SHA-256 names derived from the JSON encoding of the exact `(exchange, instrument_id, timeframe)` tuple. A detected duplicate path owner is rejected. Display symbols and subscription order do not determine the path.
- Validated SQLite state restores account totals, total bars, an open Trade, and closed Trade history. The new store return field for closed Trade snapshots is read only after existing whole-ledger validation succeeds. Conflicting pre-existing in-memory Trade/account-ledger state is rejected.
- The realtime runtime refuses to combine the lifecycle database with `TradeSimulator` JSON persistence.

## Important recovery limitation

The realtime runtime uses shared portfolio callbacks. The lifecycle database does not persist or restore `PortfolioRiskManager` registrations, `PortfolioState` reservations, or `_reservation_by_symbol`. Therefore, if SQLite contains an open Trade and the BrokerEngine has a portfolio-release callback, startup fails closed with `LifecycleConflict` rather than resuming with an unproven external reservation. This means the production realtime route cannot yet automatically resume an open Trade under the normal shared portfolio wiring. It can restore account and closed-trade history when no open Trade exists. An operator reconciliation tool is still absent.

Other bounded limitations:

- The integration applies only where a lifecycle-store directory is explicitly configured. Other `RealTimeEngine`/`PaperRuntime` callers remain volatile and do not get H3 guarantees.
- A duplicate completed candle key remains accepted by the current SQLite schema (M1); this milestone does not define replay/deduplication semantics.
- The global PAPER cost settings are read while constructing a `CostSpec` from separate configuration values, and the profile label is read separately. There is no shared configuration lock proving an atomic multi-field cost update during capture.
- Focused refusal tests cover portfolio-gate, kill-switch, geometry, gross R:R, post-cost, invalid-Trade, and simulator refusal through this route. Other exception and persistence-commit boundaries are not fully fault-injected.
- Crash-boundary fault injection, commit-failure/corrupt-database matrices, closed-ledger restart equality, concurrent subscriptions, and multiple real instrument path collisions remain untested here.
- Store transactions establish SQLite transaction atomicity/process-recovery behavior only. No OS crash, power-loss, network-filesystem, or removable-media durability guarantee is claimed.
- `VerifiedPaperRuntime` and research queue execution remain outside this implementation.

## Verification

Environment: Windows, CPython 3.12.  
Manifest snapshot at test start: 2,739 entries; pytest snapshot guard reported pristine trees, no added files, and no restores.

| Scope | Command | Result | Exit |
|---|---|---:|---:|
| H3 focused integration | `python -m pytest tests/test_paper_runtime_h3_lifecycle.py -q` | 6 passed, 6 refusal-branch subtests; 8.87 s | 0 |
| Broker and live-boundary regression | `python -m pytest tests/test_broker_engine.py tests/test_live_boundary_14.py tests/test_live_block_11.py -q` | 71 passed; 6.91 s | 0 |
| Paper main wiring | `python -m pytest tests/test_paper_main_runtime.py -q` | 8 passed; 4.16 s | 0 |
| Realtime chain recovery-focused tests | `python -m pytest tests/test_realtime_chain_11c.py::TestRealtimePaperChain11C::test_full_chain_market_data_to_reconciliation tests/test_realtime_chain_11c.py::TestRestartRecovery11C::test_no_persistent_trading_state tests/test_realtime_chain_11c.py::TestRestartRecovery11C::test_clean_restart_rebuilds_state -q` | 3 passed | 0 |
| Lifecycle store including H1/H2 | `python -m pytest tests/test_paper_policy_lifecycle_store.py -q` | 36 passed; 24.33 s | 0 |
| Paper runtime/accounting regression | `python -m pytest tests/test_paper_runtime_boundary_certification.py tests/test_paper_trading.py tests/test_paper_economics_unified_13.py -q` | 35 passed; 5.71 s | 0 |

An earlier combined realtime command was interrupted because it included long soak cases and did not yield a completed pytest summary. It is not counted as a pass. A first broker/live run had 70 passes and one temporary `build_paper_engine` signature error; the signature was corrected and the full listed broker/live command then passed. One focused test fixture run initially failed on its own constructor/patch/cleanup issues; the final focused run above passed.

Realtime chain recovery-focused selection passed 3 tests in 20.37 s. Not run: full canonical repository suite; every H3 refusal branch; a complete restart/fault-injection matrix; OS/power-loss tests. No historical artifacts were rebuilt.

## Changed paths in the H3 implementation

- `core/runtime/paper_lifecycle_coordinator.py` — new PAPER-only coordinator.
- `core/runtime/paper_runtime.py` — optional coordinator/store wiring and store close on retirement.
- `core/runtime/realtime_engine.py` — optional, collision-resistant per-instrument store path assignment.
- `core/runtime/paper_main.py` — forwards explicit lifecycle directory.
- `main.py` — production PAPER startup supplies the repository runtime-data directory.
- `core/live/broker_engine.py` — opt-in dry-run hooks, captured policy/cost use, D5 PAPER behavior, and active-lifecycle route guard.
- `core/paper_trading/paper_lifecycle_store.py` — validated closed Trade snapshots returned for report-ledger restoration.
- `tests/test_paper_runtime_h3_lifecycle.py` — focused integration regressions.
- `BUILD_MANIFEST.sha256` — canonical manifest update.
- `docs/production/PAPER_RUNTIME_H3_IMPLEMENTATION.md` — this record.

## Decision and release classification

H3 is **PARTIALLY IMPLEMENTED, NOT CLOSED**. Captured policy/cost use, same-candle registered-order terminalization, D5 behavior, and basic store restoration have focused evidence. The open-Trade portfolio-reservation recovery gap and the untested refusal/failure matrix prevent a full D6/H3 conformance claim. Preserve fail-closed startup on that condition. Do not expand to LIVE, alter execution authority, or treat this milestone as a profitability or production-readiness result.
