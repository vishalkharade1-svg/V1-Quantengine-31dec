# Phase 1C — Failure and Gap Report

## Confirmed defects reproduced and corrected

### 1. Instrument-scope substitution during restore

**Evidence:** A focused isolated test created an open Trade with `canonical_id=DELTA:BTC:1m:...`, then restarted the same SQLite lifecycle store under an instrument with the same display symbol but a different instrument ID. Before the correction, the test observed that construction did not raise, so the persisted Trade could be exposed to the wrong instrument runtime. The risk was reproduced before the correction.

**Correction:** `PaperRuntimeLifecycle` now validates the persisted Trade's canonical exchange/instrument/timeframe/direction and symbol against the configured runtime during restore. It checks the same scope before processing a candle and before routing a registered order. Restore conflicts raise `LifecycleConflict`; the database record is left intact. Focused post-fix lifecycle coverage passed.

### 2. JSON/preloaded Trade without linked lifecycle provenance

**Evidence:** The simulator supports an independent JSON `state_path`, while `PaperRuntime` previously accepted that path when no SQLite lifecycle store was configured. A disposable pre-fix test reproduced constructor acceptance of a persisted simulator state with no linked policy capture/lifecycle authority.

**Correction:** `PaperRuntime` now refuses construction if a simulator has a `state_path` or a preloaded `current_trade` and no lifecycle store is provided. This is a startup refusal only; it does not delete, rewrite, retry or adopt the state. The post-fix guard tests passed.

### 3. Repeated restore duplicated closed Trades in memory

**Evidence:** The Strategy A/B restart test was extended to close the restored Trade and call `PaperRuntimeLifecycle.restore` again. Before the correction, the supported restore path compared the current completed ledger with SQLite, then appended the same closed Trade again. The isolated test failed with engine registry count `2` instead of `1`.

**Correction:** `restore` now validates an already-loaded engine and simulator completed ledger against SQLite and skips re-adding those rows. An empty in-memory ledger is still populated from the validated store. The focused reproduction and combined lifecycle/store suite passed after the change.

## Remaining limitations and unverified behavior

1. **Lifecycle store is optional at orchestrator level.** `RealTimeEngine.lifecycle_store_dir` may be unset. Fresh non-persisted PAPER runtimes can operate in memory, but they do not provide restart identity restoration. The new runtime constructor blocks a persisted/preloaded Trade without the lifecycle store; it does not make every deployment configure a lifecycle directory.
2. **No cryptographic integrity proof.** SQLite foreign keys and application-level consistency checks link Trade, order, decision, candle, account and policy context. There is no content hash, signature or hash-chained event audit to independently detect deliberate coordinated rewriting.
3. **Historical definition retention is referenced, not fully certified at restore.** Trade and capture preserve strategy version and metadata version, and the manager can retain version history. `PaperLifecycleStore.load_state` validates Trade-to-capture version equality but does not require the current registry to resolve the exact historical definition before allowing the owning strategy to continue managing the stored Trade. No replacement version is written; whether management requires the old definition object remains a future contract question.
4. **Low-level simulator entry points.** `TradeSimulator.update` and `request_exit` do not take an actor/strategy identity. Supported `PaperRuntime`/`BrokerEngine` execution checks ownership before calling management, but arbitrary in-process code can bypass that boundary. No such manual dashboard/API operation was found in the inspected route code.
5. **Strategy identity is not a universal capability token.** A syntactically valid strategy ID and persisted match establish the current application-level ownership check; they do not authenticate a human operator or an external caller.
6. **No quarantine subsystem.** Restore conflicts fail with diagnostics and preserve the SQLite record. The architecture does not move the record into a separate quarantine store or offer an operator resolution UI.
7. **Restart semantics are bounded.** Focused tests cover process exit before SQLite commit and process exit after durable candle-start persistence, plus recovery blocking. They do not cover process interruption between TradeSimulator mutation and lifecycle persistence, power loss, storage hardware failure, or multi-process concurrency.
8. **Scope fields.** Instrument identity is represented inside existing `Trade.canonical_id` rather than separate `exchange` and `instrument_id` Trade fields. The store validates this representation at restore/runtime boundaries. Trade creation in `TradeSimulator.open_trade` copies the canonical ID; a missing value is rejected by lifecycle validation when the runtime uses the lifecycle coordinator.

## Work explicitly deferred to Phase 1D

- Atomicity and interruption behavior across TradeSimulator memory, registry transitions and SQLite.
- Recovery after process termination between simulator mutation and persistence completion.
- Durable global halt/reconciliation barrier across restart.
- SQLite journaling/synchronous configuration and power-loss claims.
- Operator-assisted handling of unresolved or quarantined records.
- Recovery of external reservation state.

No Phase 1D mechanism was implemented. OS-crash/power-loss durability remains **NOT ESTABLISHED**.
